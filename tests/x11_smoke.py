"""Linux CI only. Exercise real focus, mouse, Ctrl+A/C and UTF-8 clipboard."""
import multiprocessing
import os
import tempfile
import json
import time
from pathlib import Path

from collector.desktop import Desktop
from collector.parser import parse
from collector.verify import verify
from collector.vision import frame
from collector.scan import read_page


def window():
    import tkinter as tk
    root = tk.Tk()
    root.title("自观显示")
    text = tk.Text(root)
    text.pack()
    text.insert("1.0", Path("examples/zuuu.txt").read_text(encoding="utf8"))

    def select_all(event):
        text.tag_add("sel", "1.0", "end-1c")
        print("Ctrl+A received", flush=True)
        return "break"  # suppress Tk's default move-to-line-start

    drop_first = True

    def copy(event):
        nonlocal drop_first
        if drop_first:
            drop_first = False
            print("Simulating a missed copy while loading", flush=True)
            return "break"
        root.clipboard_clear()
        root.clipboard_append(text.get("sel.first", "sel.last"))
        print("Ctrl+C received", flush=True)
        return "break"

    def switch(event):
        raw = Path("examples/zuuu.txt").read_text(encoding="utf8")
        if event.x >= 160:
            tabs, detail = raw.split("最新")
            raw = tabs + "最新" + detail.replace("20R", "20L").replace("02L", "02R")
        text.delete("1.0", "end")
        text.insert("1.0", raw)

    text.bind("<Button-1>", switch)
    text.bind("<Control-a>", select_all)
    text.bind("<Control-c>", copy)
    root.after(300, text.focus_force)
    root.mainloop()


def confirm_points(x, y):
    d = Desktop("自观显示")
    for dx in (80, 240, 320):
        time.sleep(1)
        d.motion(d.display, -1, x+dx, y+45, 0)
        code = d.keycode(d.display, 0xffe1)
        for state in (1, 0):
            d.key(d.display, code, state, 0)
            d.sync(d.display, 0)
            time.sleep(.15)


if __name__ == "__main__":
    process = multiprocessing.Process(target=window)
    process.start()
    try:
        time.sleep(1)
        d = Desktop("自观显示")
        assert frame(d, d.bounds()).shape == d.bounds()[2:][::-1]
        d.click([80, 60])
        assert d.point() == [80, 60]
        assert read_page(d, "ZUUU")["icao"] == "ZUUU"
        assert parse(d.copy())["stations"]["20R"]["temperature_c"] == 11.25
        with tempfile.TemporaryDirectory() as tmp:
            original = os.getcwd()
            os.chdir(tmp)
            helper = multiprocessing.get_context("spawn").Process(target=confirm_points, args=d.bounds()[:2])
            helper.start()
            try:
                config = json.loads(verify(d).read_text())
                assert config["tabs"]["2"] == [[80, 45], [240, 45]]
                assert config["airport_button"] == [320, 45]
            finally:
                helper.join(5)
                os.chdir(original)
    finally:
        process.terminate()
        process.join()
