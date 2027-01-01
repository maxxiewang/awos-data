"""X11 only. Operate on a single foreground window, never steal focus."""
import ctypes as C
import os
import time
from uuid import uuid4


class ClipboardTimeout(RuntimeError):
    """The active window did not publish a new text selection."""


class Desktop:
    def __init__(self, title):
        if os.getenv("XDG_SESSION_TYPE") == "wayland" or not os.getenv("DISPLAY"):
            raise RuntimeError("请在 Linux Mint 的 X11 图形桌面运行")
        import tkinter as tk
        self.tk = tk.Tk()
        self.tk.withdraw()
        self.tk.update()
        self.title = title
        self.window = None
        self.scan_size = None
        x = C.CDLL("libX11.so.6")
        xt = C.CDLL("libXtst.so.6")
        ptr, num, integer = C.c_void_p, C.c_ulong, C.c_int

        def bind(func, result, *args):
            func.argtypes = args
            func.restype = result
            return func

        self.display = bind(x.XOpenDisplay, ptr, C.c_char_p)(None)
        if not self.display:
            raise RuntimeError("无法连接 X11")
        self.root = bind(x.XDefaultRootWindow, num, ptr)(self.display)
        self.atom = bind(x.XInternAtom, num, ptr, C.c_char_p, integer)
        self.prop = bind(x.XGetWindowProperty, integer, ptr, num, num, C.c_long,
                         C.c_long, integer, num, ptr, ptr, ptr, ptr, ptr)
        self.translate = bind(x.XTranslateCoordinates, integer, ptr, num, num,
                              integer, integer, ptr, ptr, ptr)
        self.geometry = bind(x.XGetGeometry, integer, ptr, num, *([ptr]*7))
        self.free = bind(x.XFree, integer, ptr)
        self.sync = bind(x.XSync, integer, ptr, integer)
        self.keymap = bind(x.XQueryKeymap, integer, ptr, ptr)
        self.keycode = bind(x.XKeysymToKeycode, C.c_ubyte, ptr, num)
        self.key = bind(xt.XTestFakeKeyEvent, integer, ptr, C.c_uint, integer, num)
        self.button = bind(xt.XTestFakeButtonEvent, integer, ptr, C.c_uint, integer, num)
        self.motion = bind(xt.XTestFakeMotionEvent, integer, ptr, integer, integer, integer, num)

    def property(self, win, name):
        kind, count, left = C.c_ulong(), C.c_ulong(), C.c_ulong()
        fmt, buf = C.c_int(), C.c_void_p()
        status = self.prop(self.display, win, self.atom(self.display, name, 0),
                           0, 1024, 0, 0, *map(C.byref, (kind, fmt, count, left, buf)))
        try:
            if status or not count.value:
                return None
            if fmt.value == 32:
                return C.c_ulong.from_address(buf.value).value
            if fmt.value == 8:
                return C.string_at(buf, count.value).decode("utf8", "replace")
        finally:
            if buf.value:
                self.free(buf)

    def keys(self, *symbols):
        state = (C.c_ubyte * 32)()
        self.keymap(self.display, state)

        def down(symbol):
            code = self.keycode(self.display, symbol)
            return bool(state[code // 8] & (1 << (code % 8)))

        return tuple(map(down, symbols))

    def confirm_keys(self):
        return self.keys(0xffe1, 0xff1b)  # Left Shift, Escape

    def check(self):
        win = self.property(self.root, b"_NET_ACTIVE_WINDOW")
        if not win or self.window not in (None, win):
            raise RuntimeError("目标窗口失去焦点")
        name = self.property(win, b"_NET_WM_NAME") or self.property(win, b"WM_NAME") or ""
        if not self.title or self.title not in name:
            raise RuntimeError("前台窗口标题不匹配")
        if self.title == "微信":
            wm_class = self.property(win, b"WM_CLASS") or ""
            if "wechatappex" not in wm_class.lower():
                raise RuntimeError("请切换到微信网页窗口 WeChatAppEx")
        self.window = win

    def begin_scan(self):
        """Bind to the foreground WeChat webview only at a fresh recognition boundary."""
        self.window = None
        self.scan_size = None
        geometry = self.bounds()
        self.scan_size = geometry[2:]
        return geometry

    def bounds(self):
        self.check()
        root, child = C.c_ulong(), C.c_ulong()
        x, y, w, h, border, depth = [C.c_int() for _ in range(6)]
        if not self.geometry(self.display, self.window,
                             *map(C.byref, (root, x, y, w, h, border, depth))):
            raise RuntimeError("无法获取窗口大小")
        if not self.translate(self.display, self.window, self.root, 0, 0,
                              *map(C.byref, (x, y, child))):
            raise RuntimeError("无法定位窗口")
        if self.scan_size and (w.value, h.value) != self.scan_size:
            raise RuntimeError("采集中窗口尺寸改变，需要重新识别")
        return x.value, y.value, w.value, h.value

    def point(self):
        x, y, w, h = self.bounds()
        px, py = self.tk.winfo_pointerxy()
        if not (0 <= px-x < w and 0 <= py-y < h):
            raise RuntimeError("鼠标不在目标窗口内")
        return [px-x, py-y]

    def move(self, point):
        left, top, w, h = self.bounds()
        dx, dy = point
        if not (0 <= dx < w and 0 <= dy < h):
            raise RuntimeError("坐标在窗口之外")
        x, y = left+dx, top+dy
        if not (0 <= x < self.tk.winfo_screenwidth() and 0 <= y < self.tk.winfo_screenheight()):
            raise RuntimeError(f"鼠标目标 ({x}, {y}) 超出屏幕，请移动微信窗口")
        self.motion(self.display, -1, x, y, 0)
        self.sync(self.display, 0)
        self.check()

    def click(self, point, *, deliberate=False):
        self.move(point)
        if deliberate:
            time.sleep(.15)
            self.check()
        self.button(self.display, 1, 1, 0)
        self.button(self.display, 1, 0, 80 if deliberate else 0)
        self.sync(self.display, 0)

    def shift_tabs(self, y, direction):
        """Send a horizontal wheel event on the runway strip."""
        width = self.bounds()[2]
        self.move([width//2, y])
        button = 7 if direction > 0 else 6
        for pressed in (1, 0):
            self.button(self.display, button, pressed, 0)
        self.sync(self.display, 0)

    def shortcut(self, key_name):
        self.check()
        ctrl = self.keycode(self.display, 0xffe3)
        keysym = 0xff50 if key_name == "Home" else ord(key_name)
        key = self.keycode(self.display, keysym)
        for code, pressed in ((ctrl, 1), (key, 1), (key, 0), (ctrl, 0)):
            self.key(self.display, code, pressed, 0)
        self.sync(self.display, 0)

    def copy(self):
        import tkinter as tk
        self.check()
        marker = uuid4().hex
        self.tk.clipboard_clear()
        self.tk.clipboard_append(marker)
        self.tk.update()
        self.shortcut("a")
        time.sleep(.15)
        self.shortcut("c")
        for _ in range(25):
            time.sleep(.08)
            self.tk.update()
            self.check()
            try:
                text = self.tk.clipboard_get(type="UTF8_STRING")
            except tk.TclError:
                continue
            if text.strip() and text != marker:
                return text
        raise ClipboardTimeout("剪贴板未更新")

    def shortcut_home(self):
        self.check()
        home = self.keycode(self.display, 0xff50)
        for pressed in (1, 0):
            self.key(self.display, home, pressed, 0)
        self.sync(self.display, 0)

    def scroll(self, steps):
        if abs(steps) > 100:
            raise ValueError("滚动步数超限")
        for _ in range(abs(steps)):
            self.check()
            for pressed in (1, 0):
                self.button(self.display, 5 if steps > 0 else 4, pressed, 0)
            self.sync(self.display, 0)
            time.sleep(.06)
