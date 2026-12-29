"""Locate a calibrated airport name + ICAO label in the visible X11 window."""
import base64
import logging
import time

try:
    import cv2
    import numpy as np
    from PIL import ImageGrab
except ImportError as exc:
    raise RuntimeError("请安装 sudo apt install python3-opencv python3-pil") from exc


def frame(desktop, geometry):
    if desktop.bounds() != geometry:
        raise RuntimeError("微信窗口发生变化")
    x, y, w, h = geometry
    sw, sh = desktop.tk.winfo_screenwidth(), desktop.tk.winfo_screenheight()
    left, top = max(0, x), max(0, y)
    right, bottom = min(sw, x+w), min(sh, y+h)
    clipped = (left-x, top-y, x+w-right, y+h-bottom)
    # Allow a narrow frame/shadow, but never guess when content is far off screen.
    if max(clipped) > 32 or right <= left or bottom <= top:
        raise RuntimeError(f"请将微信窗口移回屏幕，窗口 {geometry}，屏幕 {sw}×{sh}，"
                           f"左上右下越界像素 {clipped}")
    image = ImageGrab.grab(bbox=(left, top, right, bottom), xdisplay="")
    if desktop.bounds() != geometry:
        raise RuntimeError("截图期间窗口发生变化")
    gray = np.asarray(image.convert("L"))
    if not any(clipped):
        return gray
    key = (geometry, sw, sh)
    if getattr(desktop, "_last_clip", None) != key:
        logging.info("使用可见区域，窗口 %s，屏幕 %d×%d，左上右下越界像素 %s",
                     geometry, sw, sh, clipped)
        desktop._last_clip = key
    # Preserve window-relative coordinates. White side padding would be
    # mistaken for lettering in the blue banner, so use each row's background.
    canvas = np.full((h, w), 255, dtype=np.uint8)
    visible = canvas[top-y:bottom-y]
    if clipped[0] or clipped[2]:
        visible[:] = np.median(gray, axis=1, keepdims=True)
    visible[:, left-x:right-x] = gray
    return canvas


def stable(desktop, geometry):
    prev = frame(desktop, geometry)
    for _ in range(15):
        time.sleep(.14)
        current = frame(desktop, geometry)
        if cv2.mean(cv2.absdiff(prev, current))[0] < .35:
            return current
        prev = current
    raise RuntimeError("机场列表持续变化，请等滚动停止")


def crop_label(gray, point):
    """Keep only the text band at the pointer, excluding scrollbars and separators."""
    x, y = point
    h, w = gray.shape
    ink = gray[:, :int(w*.95)] < 155
    lines = ink.sum(axis=1)
    mask = ((lines >= 3) & (lines < w*.8)).astype("uint8")[:, None]
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((4, 1), np.uint8))
    edges = np.flatnonzero(np.diff(np.r_[0, mask[:, 0], 0]))
    bands = [(a, b) for a, b in edges.reshape(-1, 2)
             if a-3 <= y < b+3 and 8 <= b-a <= 80]
    if len(bands) != 1:
        raise ValueError("请把鼠标放在机场名称或四字代码的文字正中，确保整行可见")
    top, bottom = bands[0]
    height = bottom-top
    cols = np.flatnonzero(ink[top:bottom].any(axis=0))
    groups = np.split(cols, np.flatnonzero(np.diff(cols) > 2*height)+1)
    group = next((g for g in groups if g[0]-3 <= x <= g[-1]+3), None)
    if (group is None or group[-1]-group[0] < height*5 or top < 4 or bottom+4 > h):
        raise ValueError("未找到完整机场名称和代码，请将整行滚动到窗口中部")
    return gray[top-3:bottom+3, max(0, group[0]-3):group[-1]+4].copy()


def locate(gray, label):
    h, w = label.shape
    if h > gray.shape[0] or w > gray.shape[1] or label.std() < 10:
        raise ValueError("机场模板无效，请重新标定")
    scores = cv2.matchTemplate(gray, label, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score < .91:
        return None
    scores[max(0, y-h):y+h+1, max(0, x-w):x+w+1] = -1
    if cv2.minMaxLoc(scores)[1] > score-.05:
        raise RuntimeError("多个候选机场过于相似，已停止点击")
    return [x+w//2, y+h//2]


def learn(desktop, geometry, point):
    time.sleep(.25)
    gray = stable(desktop, geometry)
    label = crop_label(gray, point)
    center = locate(gray, label)
    if center is None or abs(center[1]-point[1]) > label.shape[0]:
        raise RuntimeError("模板复核失败，请重新标定")
    ok, data = cv2.imencode(".png", label)
    if not ok:
        raise RuntimeError("机场模板编码失败")
    return base64.b64encode(data).decode("ascii"), center


def select(desktop, config, airport, *, list_open=False):
    data = base64.b64decode(config["airport_templates"][airport], validate=True)
    label = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    if label is None:
        raise ValueError(f"{airport} 模板损坏")
    geometry = desktop.bounds()
    _, _, width, height = geometry
    if not list_open:
        desktop.click(config["airport_button"])
        time.sleep(config["settle"])
    desktop.shortcut_home()
    time.sleep(.55)
    previous, stationary = None, 0
    for _ in range(100):
        if desktop.confirm_keys()[1]:
            raise RuntimeError("已取消机场搜索")
        gray = stable(desktop, geometry)
        pos = locate(gray, label)
        if pos is not None:
            # Never click a stale position while the list is still moving.
            if locate(stable(desktop, geometry), label) != pos:
                continue
            print(f"OpenCV 已定位 {airport} {pos}", flush=True)
            desktop.click(pos)
            time.sleep(config["settle"])
            return
        if previous is not None:
            delta = cv2.mean(cv2.absdiff(previous, gray))[0]
            stationary = stationary+1 if delta < .35 else 0
            if stationary >= 2:
                break
        previous = gray
        desktop.move([width//2, height//2])
        desktop.scroll(1)
        time.sleep(.22)
    raise RuntimeError(f"列表未找到 {airport}，未点击。请检查字号、缩放或重新标定")
