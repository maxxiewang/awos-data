"""Guided airport selection with a reproducible Home-relative scroll sequence."""
import argparse
import json
import re
import time
from pathlib import Path

from .desktop import Desktop
from .parser import parse
from .scan import cycle, navigate, read_page, scroll_list
from .verify import record, verify


def choose(desktop, airport, geometry):
    steps = []
    held = None
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        desktop.tk.update()
        if desktop.bounds() != geometry:
            raise RuntimeError("窗口位置或尺寸变化，请重新运行")
        shift, ctrl, reset, cancel = desktop.keys(0xffe1, 0xffe3, 0xff50, 0xff1b)
        if cancel:
            raise RuntimeError("已取消")
        if reset:
            held = "home"
        elif ctrl:
            held = "scroll"
        elif shift:
            held = "select"
        elif held:
            if held == "select":
                return steps + [desktop.point()]
            if held == "home":
                desktop.shortcut_home()
                steps.clear()
            else:
                scroll_list(desktop, 3)
                steps.append(3)
            held = None
            time.sleep(.45)
            deadline = time.monotonic() + 240
        time.sleep(.03)
    raise RuntimeError(f"{airport} 标定超时")


class Preview:
    def __init__(self):
        self.count = 0

    def save(self, event):
        self.count += 1
        message = f"已核对 {event['icao']}  {event['runway']}"
        print(message, event["observed_at"], flush=True)


def confirm_selection(desktop, show, cfg, code, point, geometry):
    def recover():
        show(f"{code} 复制失败 · 仍在列表请按 Esc",
             "若已进入观测页，悬停在表格正文空白处，轻按左 Shift")
        pos = record(desktop, f"{code} 正文焦点", geometry)
        show("", "")
        desktop.click(pos)
        cfg.setdefault("body_focus", {})[code] = pos
        time.sleep(.25)

    print(f"点击 {code} {point}，等待观测页加载", flush=True)
    desktop.click(point)
    time.sleep(cfg["settle"])
    show(f"正在读取 {code} 观测页", "等待复制和校验，请勿操作")
    try:
        return read_page(desktop, code, recover=recover)
    finally:
        show("", "")


def calibrate(desktop, show, output, codes):
    path = Path(output)
    original = path.read_bytes()
    cfg = json.loads(original)
    geometry = desktop.bounds()
    if list(geometry[2:]) != cfg.get("window_size") or not cfg.get("airport_button"):
        raise RuntimeError("请恢复原窗口尺寸，或先运行 ./verify.sh 标定机场按钮")
    parse(desktop.copy())  # refuse to start from the airport list or unrelated page
    settle = cfg["settle"]
    cfg["airports"] = {}
    cfg["airport_tabs"] = {k: v for k, v in cfg.get("airport_tabs", {}).items() if k in codes}
    for code in codes:
        actions = [cfg["airport_button"], "home"]
        show(f"正在打开机场列表 · {code}", "等待列表回到顶部")
        navigate(desktop, actions, settle)
        show(f"找到 {code} 后悬停行中央，轻按左 Shift",
             "左 Ctrl 下滚 · Home 回顶部 · Esc 退出 · 不要手动滚轮")
        moves = choose(desktop, code, geometry)
        show("", "")
        first = confirm_selection(desktop, show, cfg, code, moves[-1], geometry)
        cfg["airports"][code] = actions + moves
        labels = first["runway_tabs"]
        known = cfg["airport_tabs"].get(code, cfg["tabs"].get(str(len(labels)), []))
        if len(labels) > 1 and len(known) != len(labels):
            positions = []
            for label in labels:
                prompt = f"{code} · 标定跑道 {label}"
                show(prompt, "悬停在跑道标签中心，轻按左 Shift")
                positions.append(record(desktop, prompt, geometry))
            cfg["airport_tabs"][code] = positions
        print(f"{code} 已选中，跑道 {', '.join(labels)}", flush=True)

    show("开始回放所有机场和跑道", "无需操作，本轮不入队、不上传")
    time.sleep(1.5)
    show("", "")
    preview = Preview()
    cycle(desktop, cfg, preview)
    if path.read_bytes() != original:
        raise RuntimeError("配置已被其他进程修改，未覆盖")
    backup = path.parent / "data" / f"config-before-airports-{time.time_ns()}.json"
    backup.parent.mkdir(exist_ok=True)
    backup.write_bytes(original)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    temp.replace(path)
    print(f"验证通过：{len(codes)} 个机场，{preview.count} 组跑道。已更新 {path}，原配置备份在 {backup}")


def main():
    parser = argparse.ArgumentParser(description="标定并验证完整目标机场列表")
    parser.add_argument("codes", nargs="*", default=["ZSPD", "ZUUU"])
    args = parser.parse_args()
    codes = [s.upper() for s in args.codes]
    if len(set(codes)) != len(codes) or not all(re.fullmatch("[A-Z]{4}", s) for s in codes):
        parser.error("请提供不重复的四字母机场代码")
    print("验证通过后将替换机场列表为", *codes)
    desktop = Desktop("微信")
    print("10 秒内切到已标定的微信观测页并点击正文，保持前台", flush=True)
    time.sleep(10)
    verify(desktop, lambda d, show, path: calibrate(d, show, path, codes))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError) as exc:
        raise SystemExit(f"标定停止 · {exc}")
