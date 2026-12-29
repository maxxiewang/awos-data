"""Linux CI only. Exercise real focus, mouse, Ctrl+A/C and UTF-8 clipboard."""
import multiprocessing
import time
from pathlib import Path

from collector.desktop import Desktop
from collector.parser import parse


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

    def copy(event):
        root.clipboard_clear()
        root.clipboard_append(text.get("sel.first", "sel.last"))
        print("Ctrl+C received", flush=True)
        return "break"

    text.bind("<Control-a>", select_all)
    text.bind("<Control-c>", copy)
    root.after(300, text.focus_force)
    root.mainloop()


if __name__ == "__main__":
    process = multiprocessing.Process(target=window)
    process.start()
    try:
        time.sleep(1)
        d = Desktop("自观显示")
        d.click([80, 60])
        assert d.point() == [80, 60]
        assert parse(d.copy())["icao"] == "ZUUU"
        assert parse(d.copy())["stations"]["20R"]["temperature_c"] == 11.25
    finally:
        process.terminate()
        process.join()
