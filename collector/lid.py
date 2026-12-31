"""Keep the active X11 laptop panel available to the foreground collector."""
import logging
import re
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path

log = logging.getLogger(__name__)
XFCONF = ("xfconf-query", "-c", "xfce4-power-manager",
          "-p", "/xfce4-power-manager/logind-handle-lid-switch")
ERRORS = (OSError, subprocess.SubprocessError)


def command(*args):
    return subprocess.check_output(args, text=True, timeout=4).strip()


def panel_mode():
    """Return active mode and refresh rate, empty mode if off, None if absent."""
    lines = iter(command("xrandr", "--current").splitlines())
    for line in lines:
        if not line.startswith("eDP-1 connected "):
            continue
        match = re.search(r"(\d+x\d+)\+\d+\+\d+", line)
        if not match:
            return "", None
        for detail in lines:
            if not detail.startswith(" "):
                break
            rate = re.search(r"([0-9.]+)\*", detail)
            if rate:
                return match[1], rate[1]
        return match[1], None
    return None, None


def watch(stop, sensor, mode, rate):
    attempts = 0
    pending = closed = False
    while not stop.wait(2):
        try:
            if sensor.read_text().split()[-1:] != ["closed"]:
                closed = pending = False
                attempts = 0
                continue
            if not closed:
                log.info("检测到合盖，监控 eDP-1 显示输出")
                closed = True
            current, _ = panel_mode()
            if current:
                if pending:
                    log.info("已确认 eDP-1 恢复显示输出 %s", current)
                    pending = False
                continue
            if current is None or attempts >= 3 or stop.is_set():
                if pending and attempts >= 3:
                    log.warning("三次恢复后仍未检测到显示输出，请开盖检查")
                    pending = False
                continue
            attempts += 1
            pending = True
            log.warning("合盖后 eDP-1 输出关闭，第 %d 次尝试恢复 %s", attempts, mode)
            extra = ("--rate", rate) if rate else ()
            command("xrandr", "--output", "eDP-1", "--mode", mode, *extra)
        except ERRORS as exc:
            log.warning("合盖监控异常：%s", exc)
            stop.wait(8)


@contextmanager
def monitor_lid():
    log.setLevel(logging.INFO)
    sensor = next(Path("/proc/acpi/button/lid").glob("*/state"), None)
    mode, rate = panel_mode()
    if not sensor or not mode:
        raise RuntimeError("未检测到合盖传感器或活动 eDP-1，请开盖或使用 AWOS_LID=0 ./start.sh")
    old = command(*XFCONF)
    if old not in ("true", "false"):
        raise RuntimeError("无法读取 XFCE 合盖设置")
    stop = threading.Event()
    worker = threading.Thread(target=watch, args=(stop, sensor, mode, rate), daemon=True)
    try:
        if old == "false":
            command(*XFCONF, "-s", "true")
        worker.start()
        log.info("合盖监控已启动，eDP-1 %s，每 2 秒检测，电池供电时也生效", mode)
        yield
    finally:
        stop.set()
        if worker.ident is not None:
            worker.join()
        if old == "false":
            try:
                command(*XFCONF, "-s", old)
                log.info("已恢复 XFCE 合盖设置")
            except ERRORS as exc:
                log.error("恢复合盖设置失败 %s，请执行 %s -s false", exc, " ".join(XFCONF))
