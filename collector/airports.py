"""Verify automatic airport selection, with optional manual template capture."""
import argparse
import json
import logging
import subprocess
import time
from pathlib import Path

from .desktop import Desktop
from .targets import AIRPORTS, RUNWAY_LIMITS, require_eight
from .parser import parse
from .scan import cycle, navigate, read_page, reset_detail
from .verify import record, verify


class Preview:
    def __init__(self):
        self.count = 0

    def save(self, event):
        self.count += 1
        message = f"已核对 {event['icao']}  {event['runway']}"
        print(message, event["observed_at"], flush=True)


def confirm_selection(desktop, show, cfg, code, point, geometry):
    print(f"点击 {code} {point}，等待观测页加载", flush=True)
    desktop.click(point)
    time.sleep(cfg["settle"])
    reset_detail(desktop)
    show(f"{code} · 等待观测表格显示完整",
         "悬停在表格内空白处，轻按左 Shift · 仍在列表请按 Esc")
    try:
        pos = record(desktop, f"{code} 正文焦点", geometry)
    finally:
        show("", "")
    # Withdraw the overlay before sending any mouse or keyboard input.
    first = read_page(desktop, code, focus=pos)
    cfg.setdefault("body_focus", {})[code] = pos
    return first


def calibrate(desktop, show, output, codes):
    from .vision import learn
    path = Path(output)
    original = path.read_bytes()
    cfg = json.loads(original)
    geometry = desktop.bounds()
    if list(geometry[2:]) != cfg.get("window_size") or not cfg.get("airport_button"):
        raise RuntimeError("请恢复原窗口尺寸，或先运行 ./verify.sh 标定机场按钮")
    reset_detail(desktop)
    parse(desktop.copy())  # refuse to start from the airport list or unrelated page
    settle = cfg["settle"]
    cfg.pop("auto_layout", None)
    cfg["airports"] = {}
    cfg["airport_templates"] = {}
    cfg["airport_tabs"] = {k: v for k, v in cfg.get("airport_tabs", {}).items() if k in codes}
    for code in codes:
        actions = [cfg["airport_button"], "home"]
        show(f"正在打开机场列表 · {code}", "等待列表回到顶部")
        navigate(desktop, actions, settle)
        prompt = f"滚动找到 {code} · 悬停在机场代码文字上"
        show(prompt, "整行可见且停稳后按左 Shift · Esc 退出")
        point = record(desktop, prompt, geometry)
        show("", "")
        template, center = learn(desktop, geometry, point)
        first = confirm_selection(desktop, show, cfg, code, center, geometry)
        cfg["airport_templates"][code] = template
        cfg["airports"][code] = []
        labels = RUNWAY_LIMITS.get(code, first["runway_tabs"])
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
    save_config(path, original, cfg, preview.count)


def save_config(path, original, cfg, count, *, gaps=None):
    if (path.read_bytes() if path.exists() else None) != original:
        raise RuntimeError("配置已被其他进程修改，未覆盖")
    if original is not None:
        backup = path.parent / "data" / f"config-before-airports-{time.time_ns()}.json"
        backup.parent.mkdir(exist_ok=True)
        backup.write_bytes(original)
        print(f"原配置备份在 {backup}")
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    temp.replace(path)
    if gaps:
        print(f"部分验证通过，已核对 {count} 组，缺口 {gaps}。已保存可用配置 {path}，未上传。")
        return
    print(f"验证通过：{len(cfg['airports'])} 个机场，{count} 组跑道。已更新 {path}，未上传。")


def benchmark(desktop, cfg, rounds):
    from statistics import mean
    require_eight(cfg)
    if not cfg.get("auto_layout"):
        raise RuntimeError("请先完成八站自动验证")
    elapsed = []
    for i in range(rounds):
        print(f"开始计时 {i+1}/{rounds}", flush=True)
        preview, timing = Preview(), {}
        gaps = cycle(desktop, cfg, preview, timings=timing)
        print(f"第 {i+1} 轮核对 {preview.count} 组，用时 {timing['seconds']:.1f} 秒", flush=True)
        if not gaps:
            elapsed.append(timing["seconds"])
    if not elapsed:
        raise RuntimeError("没有完整轮次，暂不能估算完整采集耗时")
    print(f"计时汇总：完整 {len(elapsed)}/{rounds} 轮，平均 {mean(elapsed):.1f} 秒，"
          f"最快 {min(elapsed):.1f} 秒，最慢 {max(elapsed):.1f} 秒")


def main():
    parser = argparse.ArgumentParser(description="标定并验证完整目标机场列表")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--benchmark", type=int, metavar="N", help="连续计时 N 轮，仅读取配置")
    mode.add_argument("--only", choices=AIRPORTS, help="单站诊断，不写配置，不上传")
    mode.add_argument("--manual", action="store_true", help="使用旧版手工标定")
    args = parser.parse_args()
    codes = AIRPORTS
    from . import vision  # check dependencies before the countdown
    if not args.manual:
        import shutil
        if not shutil.which("tesseract"):
            parser.error("请安装 sudo apt install tesseract-ocr tesseract-ocr-eng")
    if args.benchmark is not None:
        if args.benchmark < 1:
            parser.error("计时轮数必须大于零")
        cfg = json.loads(Path("config.json").read_text(encoding="utf8"))
        print("八站连续计时，不改配置、不入队、不上传")
    elif args.only:
        codes = (args.only,)
        print("单站诊断", args.only, "仅本地保存跑道栏截图，不改配置，不上传")
    else:
        print("OpenCV 验证通过后将替换机场列表为", *codes)
    desktop = Desktop("微信")
    print("10 秒内切到微信观测详情页，保持完整可见。自动模式无需按键。", flush=True)
    time.sleep(10)
    if args.benchmark:
        benchmark(desktop, cfg, args.benchmark)
    elif args.manual:
        verify(desktop, lambda d, show, path: calibrate(d, show, path, codes))
    else:
        from .automatic import setup
        setup(desktop, Path("config.json"), codes, diagnose=bool(args.only))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"标定停止 · {exc}")
