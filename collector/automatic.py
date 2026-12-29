"""Automatic AWOS layout detection and local OCR of airport codes only."""
import re
import subprocess
import time

from .vision import cv2, np, stable, learn


def spans(mask):
    return np.flatnonzero(np.diff(np.r_[0, mask, 0])).reshape(-1, 2).tolist()


def layout(gray):
    """Find the two-line banner, right-hand pin and each tab, in client pixels."""
    h, w = gray.shape
    mode = np.array([np.argmax(np.bincount(row)) for row in gray])
    flat = (np.abs(gray - mode[:, None]) <= 5).mean(axis=1)
    banner = (flat > .45) & (mode > 65) & (mode < 165)
    for top, end in spans(banner):
        if top > h*.4 or end-top < 46 or end+18 >= h:
            continue
        light = gray[top:end] > mode[top:end, None]+40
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
        groups = spans(lower[a:b].any(axis=0))
        merged = []
        for l, r in groups:
            if merged and l-merged[-1][1] < (b-a)*.65:
                merged[-1][1] = r
            else:
                merged.append([l, r])
        tabs = [[(l+r)//2, top+len(light)//2+(a+b)//2] for l, r in merged if r-l >= b-a]
        if not tabs:
            continue
        # Use the blank margin at the left of the timestamp, below all controls.
        focus = [w//16, end+min((end-top)//3, (h-end)//2)]
        if gray[focus[1], focus[0]] < 185:
            continue
        return dict(menu=menu, focus=focus, tabs=tabs)
    raise ValueError("未识别到观测页标题和跑道，请检查页面是否完整可见")


def detail(desktop):
    geometry = desktop.bounds()
    for _ in range(8):
        try:
            return layout(stable(desktop, geometry))
        except ValueError:
            time.sleep(.35)
    raise RuntimeError("未检测到观测页，已停止点击")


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


def discover(desktop, cfg, codes):
    """Scan the airport list once, saving only requested label templates in memory."""
    geometry = desktop.bounds()
    desktop.click(cfg["airport_button"])
    time.sleep(cfg["settle"])
    desktop.shortcut_home()
    time.sleep(.5)
    missing = set(codes)
    templates = {}
    previous, stalled = None, 0
    for _ in range(100):
        if desktop.confirm_keys()[1]:
            raise RuntimeError("已取消搜索")
        gray = stable(desktop, geometry)
        items = list(candidates(gray))
        if items:
            for code, point in recognize(items):
                if code not in missing:
                    continue
                template, _ = learn(desktop, geometry, point)
                templates[code] = template
                missing.remove(code)
                print(f"已识别机场 {code}", flush=True)
        if not missing:
            return templates
        if previous is not None:
            stalled = stalled+1 if cv2.mean(cv2.absdiff(gray, previous))[0] < .35 else 0
            if stalled >= 2:
                break
        previous = gray
        desktop.move([geometry[2]//2, geometry[3]//2])
        desktop.scroll(1)
        time.sleep(.22)
    raise RuntimeError("未识别到机场 " + ", ".join(sorted(missing)) + "，原配置保留")


def setup(desktop, path, codes):
    import json
    from .airports import Preview, save_config
    from .parser import parse
    from .scan import cycle
    original = path.read_bytes() if path.exists() else None
    previous = json.loads(original) if original else {}
    header = detail(desktop)
    desktop.click(header["focus"])
    time.sleep(.4)
    parse(desktop.copy())
    desktop.click(header["focus"])  # clear selection before opening the list
    cfg = dict(interval=previous.get("interval", 60), settle=previous.get("settle", 1.2),
               window_size=list(desktop.bounds()[2:]), airport_button=header["menu"],
               airports={code: [] for code in codes}, tabs={}, auto_layout=True)
    print("正在自动查找机场，请勿操作鼠标键盘", flush=True)
    cfg["airport_templates"] = discover(desktop, cfg, codes)
    preview = Preview()
    cycle(desktop, cfg, preview, list_open=True)
    save_config(path, original, cfg, preview.count)
