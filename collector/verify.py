"""Interactive, local-only X11 calibration for the current AWOS airport."""
import json
import time
from pathlib import Path

from shared.protocol import capture
from .parser import parse
from .targets import RUNWAY_LIMITS
from .scan import read_page, reset_detail


def record(desktop, prompt, geometry):
    deadline = time.monotonic() + 120
    pressed = False
    while time.monotonic() < deadline:
        desktop.tk.update()
        if desktop.bounds() != geometry:
            raise RuntimeError("窗口位置或尺寸变化，请重新标定")
        shift, cancel = desktop.confirm_keys()
        if cancel:
            raise RuntimeError("已取消")
        if shift and not pressed:
            point = desktop.point()
            pressed = True
        if pressed and not shift:
            desktop.tk.bell()
            print(prompt, point, flush=True)
            return point
        time.sleep(.03)
    raise RuntimeError("等待标定超时")


def calibrate(desktop, show, output):
    reset_detail(desktop)
    sample = parse(desktop.copy())
    airport = sample["icao"]
    tabs = list(RUNWAY_LIMITS.get(airport, sample["runway_tabs"]))
    geometry = desktop.bounds()
    size = list(geometry[2:])
    print(f"识别到 {airport} · {len(tabs)} 组跑道 · 窗口 {size}", flush=True)
    points = []
    for i, name in enumerate(tabs + ["右上角机场切换图标"]):
        prompt = f"{airport}  {i+1}/{len(tabs)+1}   {name}"
        show(prompt, "鼠标移到目标中心，轻按左 Shift 确认 · Esc 取消")
        point = record(desktop, prompt, geometry)
        if point in points:
            raise RuntimeError("重复坐标，请重新标定")
        points.append(point)
    menu = points.pop()
    results = []
    # Click the originally active tab last to test every actual transition.
    order = sorted(tabs, key=lambda label: label == sample["runway"])
    for name in order:
        show(f"{airport}  正在验证 {name}", "请勿操作鼠标键盘，切换到其他窗口可停止")
        if desktop.bounds() != geometry:
            raise RuntimeError("窗口位置或尺寸变化，请重新标定")
        desktop.click(points[tabs.index(name)])
        time.sleep(1.2)
        reset_detail(desktop)
        event = capture(read_page(desktop, airport, name))
        if event["runway_tabs"] != sample["runway_tabs"]:
            raise RuntimeError("跑道列表发生变化")
        results.append(event)
        readings = "  ".join(f"{key}={v['temperature_c'] if v['temperature_c'] is not None else '—'}"
                             for key, v in event["stations"].items())
        print(airport, name, event["observed_at"], readings, flush=True)
    config = dict(interval=60, settle=1.2, window_size=size, airport_button=menu,
                  airports={airport: []}, tabs={str(len(tabs)): points})
    output = Path(output)
    report = Path("data") / f"verify-{time.time_ns()}.json"
    report.parent.mkdir(exist_ok=True)
    report.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8")
    if output.exists():
        output = report.with_suffix(".config.json")
    with output.open("x", encoding="utf8") as fp:
        json.dump(config, fp, ensure_ascii=False, indent=2)
        fp.write("\n")
    print(f"全部 {len(tabs)} 组验证通过。配置 {output}，本地样本 {report}，未入队、未上传。")
    return output


def verify(desktop, task=calibrate):
    import tkinter as tk
    tip = tk.Toplevel(desktop.tk)
    tip.withdraw()
    tip.overrideredirect(True)
    tip.attributes("-topmost", True)
    title = tk.Label(tip, bg="#102941", fg="#73efda", font=("Sans", 14, "bold"), pady=6)
    note = tk.Label(tip, bg="#102941", fg="white", font=("Sans", 11), padx=12, pady=6)
    title.pack(fill="x")
    note.pack(fill="x")

    def show(message, hint):
        if not message:
            tip.withdraw()
            tip.update()
            return
        title.configure(text=message)
        note.configure(text=hint)
        tip.update_idletasks()
        x = max(0, (tip.winfo_screenwidth() - tip.winfo_reqwidth()) // 2)
        y = max(0, tip.winfo_screenheight() - tip.winfo_reqheight() - 54)
        tip.geometry(f"+{x}+{y}")
        tip.deiconify()
        tip.lift()
        tip.update()

    try:
        return task(desktop, show, "config.json")
    finally:
        tip.destroy()
