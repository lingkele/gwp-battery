"""Desktop panel (Tkinter) for the wireless device battery tray app.

Tkinter owns the main thread's event loop; the pystray icon runs in a worker
thread and only talks to the window through a queue, so nothing here touches
Tk from another thread.  Closing the window just hides it -- the tray icon and
the polling thread keep running.
"""
from __future__ import annotations

import ctypes
import os
import queue
import re
import time
import tkinter as tk
from typing import Any

from gwp import mouse

BG = "#15171C"
CARD = "#1E2128"
CARD_HI = "#272B35"
FG = "#F3F5F9"
MUTED = "#98A0AC"
TRACK = "#2C313B"
HINT = "#6F7885"
COLOR_ACCENT = "#3DDC84"

UI_FONT = "Microsoft YaHei UI"
NUM_FONT = "Segoe UI Semibold"

PAGE_DETAIL = "detail"
PAGE_DEVICES = "devices"
PAGE_HELP = "help"
PAGE_MOUSE = "mouse"

RANGES = ((3600, "1 时"), (6 * 3600, "6 时"), (24 * 3600, "24 时"))
RANGE_HINT = {3600: "60 分钟前", 6 * 3600: "6 小时前", 24 * 3600: "24 小时前"}

DPI_MIN, DPI_MAX, DPI_STEP = 100, 16000, 50
DPI_PRESETS = (400, 800, 1200, 1600, 2400, 3200)

LIGHT_COLORS = (
    (0x3D, 0xDC, 0x84),   # green
    (0x00, 0xD4, 0xD4),   # cyan
    (0x00, 0x78, 0xD4),   # blue
    (0xB0, 0x72, 0xFF),   # purple
    (0xFF, 0x5A, 0x5A),   # red
    (0xFF, 0xB0, 0x20),   # amber
    (0xFF, 0xFF, 0xFF),   # white
)


def _hex(rgb) -> str:
    red, green, blue = rgb
    return f"#{red:02x}{green:02x}{blue:02x}"


def _mix(color_a: str, color_b: str, ratio: float) -> str:
    """Blend two ``#rrggbb`` colours; ratio 0 keeps a, 1 gives b."""
    ratio = max(0.0, min(1.0, ratio))
    a = [int(color_a[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(color_b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{int(x + (y - x) * ratio):02x}" for x, y in zip(a, b))


class Toggle(tk.Canvas):
    """A small on/off switch drawn on a canvas, so it matches the dark panel."""

    def __init__(self, master, text: str, value: bool, command, *, width: int,
                 height: int, font, fg: str, bg: str, accent: str) -> None:
        super().__init__(master, width=width, height=height, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._value = bool(value)
        self._command = command
        self._size = (width, height)
        self._accent = accent
        self._label = tk.Label(master, text=text, bg=bg, fg=fg, font=font,
                               anchor="w", cursor="hand2")
        self._label.bind("<Button-1>", self._on_click)
        self.bind("<Button-1>", self._on_click)
        self._redraw()

    def label(self) -> tk.Label:
        return self._label

    def get(self) -> bool:
        return self._value

    def set(self, value: bool) -> None:
        value = bool(value)
        if value != self._value:
            self._value = value
            self._redraw()

    def _on_click(self, _event=None) -> None:
        self._value = not self._value
        self._redraw()
        try:
            self._command(self._value)
        except Exception:
            pass

    def _redraw(self) -> None:
        self.delete("all")
        width, height = self._size
        pad = 2
        track = self._accent if self._value else TRACK
        radius = height / 2
        self.create_oval(pad, pad, pad + height - 2 * pad, height - pad,
                         fill=track, outline=track)
        self.create_oval(width - height + pad, pad, width - pad, height - pad,
                         fill=track, outline=track)
        self.create_rectangle(radius, pad, width - radius, height - pad,
                              fill=track, outline=track)
        knob = height - 2 * pad - 2
        cy = height / 2
        cx = (width - pad - radius) if self._value else (pad + radius)
        self.create_oval(cx - knob / 2, cy - knob / 2, cx + knob / 2, cy + knob / 2,
                         fill="#FFFFFF" if self._value else "#C6CCD6", outline="")


class Slider(tk.Canvas):
    """A flat drag slider: filled track, round knob, value rounded to a step."""

    def __init__(self, master, *, width: int, height: int, minimum: int,
                 maximum: int, step: int, value: int, command, bg: str,
                 track: str, accent: str) -> None:
        super().__init__(master, width=width, height=height, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._min = minimum
        self._max = max(maximum, minimum + step)
        self._step = step
        self._value = self._snap(value)
        self._command = command
        self._size = (width, height)
        self._track = track
        self._accent = accent
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)
        self._redraw()

    def get(self) -> int:
        return self._value

    def set(self, value: int) -> None:
        value = self._snap(value)
        if value != self._value:
            self._value = value
            self._redraw()

    def _snap(self, value: int) -> int:
        value = max(self._min, min(self._max, int(value)))
        steps = round((value - self._min) / self._step)
        return int(self._min + steps * self._step)

    def _x_for(self, value: int) -> float:
        width, _ = self._size
        pad = 10
        span = max(1, self._max - self._min)
        return pad + (width - 2 * pad) * (value - self._min) / span

    def _value_at(self, x: float) -> int:
        width, _ = self._size
        pad = 10
        ratio = (x - pad) / max(1, width - 2 * pad)
        return self._snap(self._min + (self._max - self._min) * max(0.0, min(1.0, ratio)))

    def _press(self, event) -> None:
        self._value = self._value_at(event.x)
        self._redraw()

    def _drag(self, event) -> None:
        value = self._value_at(event.x)
        if value != self._value:
            self._value = value
            self._redraw()

    def _release(self, _event=None) -> None:
        try:
            self._command(self._value)
        except Exception:
            pass

    def _redraw(self) -> None:
        self.delete("all")
        width, height = self._size
        cy = height / 2
        x = self._x_for(self._value)
        self.create_line(10, cy, width - 10, cy, fill=self._track,
                         width=4, capstyle="round")
        if x > 10:
            self.create_line(10, cy, x, cy, fill=self._accent,
                             width=4, capstyle="round")
        r = 8
        self.create_oval(x - r, cy - r, x + r, cy + r, fill="#FFFFFF", outline="")


class Panel:
    """The dark window: a detail page with the gauge and a list of devices."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self._queue: queue.Queue[dict] = queue.Queue()
        self._root: tk.Tk | None = None
        self._visible = False
        self._wanted_open = False
        self._stopping = False
        self._scale = 1.0
        self._payload: dict = {}
        self._w: dict[str, Any] = {}
        self._placed = False
        self._page = PAGE_DETAIL
        self._wanted_page = PAGE_DETAIL
        self._pages: dict[str, tk.Frame] = {}
        self._range = 3600
        self._range_chips: dict[int, tk.Label] = {}
        self._dpi_chips: dict[int, tk.Label] = {}
        self._dpi_slider: Slider | None = None
        self._light_chips: dict[int, tk.Label] = {}
        self._light_dots: list[tuple[tk.Canvas, tuple[int, int, int]]] = []
        self._light_slider: Slider | None = None
        self._light_slider_row: tk.Frame | None = None
        self._light_mode: int | None = None
        self._light_color: tuple[int, int, int] | None = None
        self._light_brightness: int | None = None
        self._light_speed: int | None = None
        self._light_enabled = False
        self._light_modes_row: tk.Frame | None = None
        self._light_colors_row: tk.Frame | None = None
        self._help_text = ""

    # -- called from the tray thread ---------------------------------------
    def push(self, payload: dict) -> None:
        self._queue.put(payload)

    def open(self, page: str | None = None) -> None:
        self._log(f"open({page})")
        if page:
            self._wanted_page = page
        self._wanted_open = True
        self.push({})

    def close(self) -> None:
        self._log("close()")
        self._wanted_open = False
        self.push({})

    def toggle(self) -> None:
        if self._visible:
            self.close()
        else:
            self.open()

    def stop(self) -> None:
        self._stopping = True
        self.push({})

    def show_help(self, text: str) -> None:
        self._queue.put({"help": text})

    # -- main thread -------------------------------------------------------
    def run(self) -> None:
        root = tk.Tk()
        self._root = root
        root.withdraw()
        self._build(root)
        root.after(120, self._pump)
        try:
            root.mainloop()
        finally:
            self._root = None

    def _pump(self) -> None:
        root = self._root
        if root is None:
            return
        if self._stopping:
            try:
                root.destroy()
            except Exception:
                pass
            return

        try:
            self._tick()
        except Exception as exc:          # never let one bad payload stop the loop
            self._log_exc("pump", exc)
        try:
            root.after(150, self._pump)
        except Exception:
            pass

    def _tick(self) -> None:
        """Drain the queue, switch pages and show/hide the window."""
        # Wake-ups (open/close/toggle) arrive as empty dicts and must never
        # shadow a real payload queued right before them: a click on a device
        # pushes a fresh snapshot and then opens the detail page, and dropping
        # that snapshot would leave the panel showing the previous device until
        # the next poll (or a manual refresh).
        payload = None
        help_text = None
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if not item:
                continue
            if "help" in item:
                help_text = str(item["help"])
            else:
                payload = item
        if help_text is not None:
            self._show_help(help_text)
        if payload:
            try:
                self._apply(payload)
            except Exception as exc:
                self._log_exc("apply", exc)

        if self._wanted_page != self._page:
            self._set_page(self._wanted_page)

        if self._wanted_open and not self._visible:
            self._show()
        elif not self._wanted_open and self._visible:
            self._hide()

    def _log_exc(self, where: str, exc: BaseException) -> None:
        logger = getattr(self.app, "log_error", None)
        if callable(logger):
            try:
                logger(where, exc)
                return
            except Exception:
                pass
        self._log(f"{where}: {exc!r}")

    def _log(self, message: str) -> None:
        if not os.environ.get("GWP_DEBUG"):
            return
        try:
            with open("panel.log", "a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%H:%M:%S')} {message}\n")
        except Exception:
            pass

    def _show(self) -> None:
        self._log("_show()")
        root = self._root
        if root is None:
            return
        self._visible = True
        root.deiconify()
        root.update_idletasks()
        if not self._placed:
            # Tk only reports a trustworthy size once the window is mapped,
            # so let it size itself and just park the window in place.
            self._placed = True
            root.geometry("")
            root.update_idletasks()
            width = root.winfo_reqwidth()
            height = root.winfo_reqheight()
            x = max(0, (root.winfo_screenwidth() - width) // 2)
            y = max(0, (root.winfo_screenheight() - height) // 3)
            root.geometry(f"+{x}+{y}")
            root.update_idletasks()
            self._dark_title_bar(root)
            if os.environ.get("GWP_DEBUG"):
                with open("layout.txt", "a", encoding="utf-8") as fh:
                    fh.write(f"mapped={root.winfo_width()}x{root.winfo_height()}"
                             f" req={root.winfo_reqwidth()}x{root.winfo_reqheight()}"
                             f" geom={root.winfo_geometry()}\n")
        root.lift()
        try:
            root.attributes("-topmost", True)
            root.after(600, lambda: root.attributes("-topmost", False))
            # A launcher that starts us minimised can make the very first
            # ShowWindow map the panel as an icon; a second deiconify restores it.
            root.after(350, self._ensure_visible)
        except Exception:
            pass

    def _ensure_visible(self) -> None:
        """Undo a minimised first mapping.

        Windows applies the launcher's STARTUPINFO show state to the first
        ShowWindow of a process, so a panel started from a minimised console
        maps as an icon and stays that way.  A second deiconify honours
        SW_RESTORE and brings it back.
        """
        root = self._root
        if root is None or not self._visible:
            return
        try:
            if root.state() == "iconic":
                self._log("ensure_visible: restore")
                root.deiconify()
                root.lift()
        except tk.TclError:
            pass

    def _dark_title_bar(self, root: tk.Tk) -> None:
        """Ask DWM for a dark caption so the frame matches the panel."""
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetParent.argtypes = [ctypes.c_void_p]
            user32.GetParent.restype = ctypes.c_void_p
            hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
            dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
            dwm.DwmSetWindowAttribute.argtypes = [
                ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
            value = ctypes.c_int(1)
            for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE
                if dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd),
                                             attribute, ctypes.byref(value),
                                             ctypes.sizeof(value)) == 0:
                    break
        except Exception:
            pass

    def _hide(self) -> None:
        self._log("_hide()")
        root = self._root
        if root is None:
            return
        self._visible = False
        root.withdraw()

    # -- pages -------------------------------------------------------------
    def _set_page(self, name: str) -> None:
        if name not in self._pages:
            name = PAGE_DETAIL
        self._page = name
        self._wanted_page = name
        frame = self._pages[name]
        for other_name, other in self._pages.items():
            if other is not frame:
                other.pack_forget()
        frame.pack(fill="both", expand=True)
        if self._root is not None:
            title = {"help": "设备电量 · 使用说明",
                     "mouse": "设备电量 · 鼠标设置"}.get(name, "设备电量")
            self._root.title(title)
        self._log(f"_set_page({name})")

        root = self._root
        if root is None:
            return
        if self._visible:
            # Both pages have different heights, so let Tk re-fit the window
            # and park it back around the same top-left corner.
            #
            # The corner comes from wm geometry, not from winfo_rootx/y: those
            # report the client area, which sits a border and a title bar below
            # and right of the frame, so feeding them into "+x+y" walked the
            # window down and right on every page change.
            x, y = self._window_pos()
            root.update_idletasks()
            root.geometry("")
            root.update_idletasks()
            width = root.winfo_width()
            height = root.winfo_height()
            x = max(0, min(x, root.winfo_screenwidth() - width))
            y = max(0, min(y, root.winfo_screenheight() - height))
            root.geometry(f"+{x}+{y}")
            self._log(f"park +{x}+{y} size {width}x{height}")
        self._apply_current_page()

    def _window_pos(self) -> tuple[int, int]:
        """Top-left corner of the window frame, in wm geometry units."""
        root = self._root
        if root is None:
            return 0, 0
        try:
            geometry = root.geometry()
        except Exception:
            return 0, 0
        match = re.search(r"([+-]\d+)([+-]\d+)$", geometry)
        if match:
            return int(match.group(1)), int(match.group(2))
        return root.winfo_rootx(), root.winfo_rooty()

    def _apply_current_page(self) -> None:
        payload = self._payload
        if not payload or self._root is None:
            return
        if self._page == PAGE_DEVICES:
            self._fill_devices(payload)
        elif self._page == PAGE_HELP:
            return
        elif self._page == PAGE_MOUSE:
            self._apply_mouse(payload)
        else:
            self._apply_detail(payload)

    # -- layout ------------------------------------------------------------
    def _build(self, root: tk.Tk) -> None:
        self._scale = self._system_scale()
        s = self._scale

        def px(value: float) -> int:
            return int(round(value * s))

        def fs(value: float) -> int:
            return max(8, int(round(value * s)))

        self._px, self._fs = px, fs

        root.title("设备电量")
        root.configure(bg=BG)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        try:
            root.iconphoto(True, self._window_image(root))
        except Exception:
            pass

        self._pages[PAGE_DETAIL] = self._build_detail(root)
        self._pages[PAGE_DEVICES] = self._build_devices(root)
        self._pages[PAGE_MOUSE] = self._build_mouse(root)
        self._pages[PAGE_HELP] = self._build_help(root)
        self._pages[PAGE_DETAIL].pack(fill="both", expand=True)

        self._apply(self.app.snapshot())
        root.update_idletasks()
        self._placed = False
        if os.environ.get("GWP_DEBUG"):
            with open("layout.txt", "w", encoding="utf-8") as fh:
                fh.write(f"scale={self._scale} root={root.winfo_width()}x{root.winfo_height()}"
                         f" req={root.winfo_reqwidth()}x{root.winfo_reqheight()}\n")

                def dump(widget, depth=0):
                    fh.write("  " * depth + f"{widget.winfo_class():12s}"
                             f" {widget.winfo_width()}x{widget.winfo_height()}"
                             f" req {widget.winfo_reqwidth()}x{widget.winfo_reqheight()}\n")
                    for child in widget.winfo_children():
                        dump(child, depth + 1)

                dump(root)

    def _build_detail(self, root: tk.Tk) -> tk.Frame:
        px, fs = self._px, self._fs
        page = tk.Frame(root, bg=BG)

        pad = px(20)
        tk.Frame(page, bg=BG, width=px(360), height=1).pack()  # stable width

        head = tk.Frame(page, bg=BG)
        head.pack(fill="x", padx=pad, pady=(px(16), 0))
        name = tk.Label(head, text="正在读取…", bg=BG, fg=FG, anchor="w",
                        font=(UI_FONT, -fs(13)), justify="left", wraplength=px(320))
        name.pack(fill="x")
        sub = tk.Label(head, text="正在读取…", bg=BG, fg=MUTED, anchor="w",
                       font=(UI_FONT, -fs(9)))
        sub.pack(fill="x", pady=(px(3), 0))
        self._w["name"] = name
        self._w["sub"] = sub

        gauge = tk.Canvas(page, width=px(210), height=px(196), bg=BG,
                          highlightthickness=0, bd=0)
        gauge.pack(pady=(px(4), 0))
        self._w["gauge"] = gauge

        status = tk.Label(page, text="", bg=BG, fg=MUTED, font=(UI_FONT, -fs(10)))
        status.pack()
        self._w["status"] = status

        detail = tk.Label(page, text="", bg=BG, fg=HINT, font=(UI_FONT, -fs(9)))
        detail.pack(pady=(px(2), 0))
        self._w["detail"] = detail

        card = tk.Frame(page, bg=CARD)
        card.pack(fill="x", padx=pad, pady=(px(12), 0))
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=px(12), pady=px(10))
        head = tk.Frame(inner, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text="电量趋势", bg=CARD, fg=MUTED, anchor="w",
                 font=(UI_FONT, -fs(9))).pack(side="left")
        chips = tk.Frame(head, bg=CARD)
        chips.pack(side="right")
        for seconds, text in RANGES:
            chip = tk.Label(chips, text=text, bg=CARD, fg=MUTED, cursor="hand2",
                            font=(UI_FONT, -fs(8)), padx=px(5), pady=px(1))
            chip.pack(side="left", padx=(px(2), 0))
            chip.bind("<Button-1>", lambda _e, s=seconds: self._on_range(s))
            self._range_chips[seconds] = chip
        self._paint_range()
        chart = tk.Canvas(inner, width=px(296), height=px(84), bg=CARD,
                          highlightthickness=0, bd=0)
        chart.pack(fill="x", pady=(px(6), 0))
        self._w["chart"] = chart

        opts = tk.Frame(page, bg=BG)
        opts.pack(fill="x", padx=pad, pady=(px(14), 0))
        self._toggles: dict[str, Toggle] = {}
        for key, text, value, command in (
            ("low", "低电量提醒（≤15%）", True, self._on_low),
            ("auto", "开机自动启动", False, self._on_autostart),
        ):
            row = tk.Frame(opts, bg=BG)
            row.pack(fill="x", pady=px(3))
            toggle = Toggle(row, text, value, command, width=px(38), height=px(22),
                            font=(UI_FONT, -fs(10)), fg=FG, bg=BG,
                            accent=COLOR_ACCENT)
            toggle.pack(side="left")
            toggle.label().pack(side="left", padx=(px(10), 0), fill="x", expand=True)
            self._toggles[key] = toggle

        buttons = tk.Frame(page, bg=BG)
        buttons.pack(fill="x", padx=pad, pady=(px(12), px(4)))
        devices_btn = tk.Button(buttons, text="所有设备", command=self._on_devices,
                                bg=CARD_HI, fg=FG, activebackground=TRACK,
                                activeforeground=FG, bd=0, relief="flat",
                                highlightthickness=0, cursor="hand2",
                                font=(UI_FONT, -fs(10)), padx=px(16), pady=px(6))
        devices_btn.pack(side="left")
        mouse_btn = tk.Button(buttons, text="鼠标设置", command=self._on_mouse,
                              bg=BG, fg=MUTED, activebackground=BG,
                              activeforeground=FG, bd=0, relief="flat",
                              highlightthickness=0, cursor="hand2",
                              font=(UI_FONT, -fs(10)), padx=px(8), pady=px(6))
        mouse_btn.pack(side="left")
        refresh_btn = tk.Button(buttons, text="立即刷新", command=self._on_refresh,
                                bg=BG, fg=MUTED, activebackground=BG,
                                activeforeground=FG, bd=0, relief="flat",
                                highlightthickness=0, cursor="hand2",
                                font=(UI_FONT, -fs(10)), padx=px(8), pady=px(6))
        refresh_btn.pack(side="left")
        quit_btn = tk.Button(buttons, text="退出", command=self._on_quit,
                             bg=BG, fg=MUTED, activebackground=BG,
                             activeforeground=FG, bd=0, relief="flat",
                             highlightthickness=0, cursor="hand2",
                             font=(UI_FONT, -fs(10)), padx=px(8), pady=px(6))
        quit_btn.pack(side="right")
        help_btn = tk.Button(buttons, text="帮助", command=self.app.show_help,
                             bg=BG, fg=MUTED, activebackground=BG,
                             activeforeground=FG, bd=0, relief="flat",
                             highlightthickness=0, cursor="hand2",
                             font=(UI_FONT, -fs(10)), padx=px(8), pady=px(6))
        help_btn.pack(side="right")
        self._hover_button(devices_btn, CARD_HI, TRACK)
        self._hover_button(mouse_btn, BG, CARD)
        self._hover_button(refresh_btn, BG, CARD)
        self._hover_button(help_btn, BG, CARD)
        self._hover_button(quit_btn, BG, CARD)

        tk.Label(page, text="关闭窗口后仍在托盘运行", bg=BG, fg=HINT,
                 font=(UI_FONT, -fs(8))).pack(pady=(0, px(10)))
        return page

    def _build_mouse(self, root: tk.Tk) -> tk.Frame:
        px, fs = self._px, self._fs
        page = tk.Frame(root, bg=BG)

        pad = px(20)
        tk.Frame(page, bg=BG, width=px(360), height=1).pack()

        head = tk.Frame(page, bg=BG)
        head.pack(fill="x", padx=pad, pady=(px(16), 0))
        tk.Label(head, text="鼠标设置", bg=BG, fg=FG, anchor="w",
                 font=(UI_FONT, -fs(13))).pack(fill="x")
        sub = tk.Label(head, text="正在读取…", bg=BG, fg=MUTED, anchor="w",
                       font=(UI_FONT, -fs(9)), wraplength=px(320), justify="left")
        sub.pack(fill="x", pady=(px(3), 0))
        self._w["mouse_sub"] = sub

        card = tk.Frame(page, bg=CARD)
        card.pack(fill="x", padx=pad, pady=(px(14), 0))
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=px(12), pady=px(10))

        row = tk.Frame(inner, bg=CARD)
        row.pack(fill="x")
        tk.Label(row, text="指针速度", bg=CARD, fg=MUTED, anchor="w",
                 font=(UI_FONT, -fs(9))).pack(side="left", pady=(px(3), 0))
        value = tk.Label(row, text="--", bg=CARD, fg=FG, anchor="e",
                         font=(NUM_FONT, -fs(17)))
        value.pack(side="right")
        tk.Label(row, text="DPI", bg=CARD, fg=MUTED, anchor="e",
                 font=(UI_FONT, -fs(8))).pack(side="right", padx=(0, px(4)),
                                               pady=(px(6), 0))
        self._w["dpi_value"] = value

        slider = Slider(inner, width=px(296), height=px(24), minimum=DPI_MIN,
                        maximum=DPI_MAX, step=DPI_STEP, value=800,
                        command=self._on_dpi, bg=CARD, track=TRACK,
                        accent=COLOR_ACCENT)
        slider.pack(fill="x", pady=(px(6), 0))
        self._dpi_slider = slider
        self._dpi_current = None

        chips = tk.Frame(inner, bg=CARD)
        chips.pack(fill="x", pady=(px(6), 0))
        for preset in DPI_PRESETS:
            chip = tk.Label(chips, text=str(preset), bg=CARD, fg=MUTED,
                            cursor="hand2", font=(UI_FONT, -fs(8)),
                            padx=px(6), pady=px(1))
            chip.pack(side="left", padx=(0, px(3)))
            chip.bind("<Button-1>", lambda _e, v=preset: self._on_dpi(v))
            self._dpi_chips[preset] = chip
        hint = tk.Label(inner, text="松开滑块即写入鼠标", bg=CARD, fg=HINT,
                        anchor="w", font=(UI_FONT, -fs(8)))
        hint.pack(fill="x", pady=(px(6), 0))
        self._w["dpi_hint"] = hint

        info = tk.Frame(page, bg=CARD)
        info.pack(fill="x", padx=pad, pady=(px(10), 0))
        body = tk.Frame(info, bg=CARD)
        body.pack(fill="x", padx=px(12), pady=px(10))
        tk.Label(body, text="固件", bg=CARD, fg=MUTED, anchor="w",
                 font=(UI_FONT, -fs(9))).pack(fill="x")
        fw = tk.Label(body, text="读取中…", bg=CARD, fg=FG, anchor="w",
                      justify="left", font=(UI_FONT, -fs(9)))
        fw.pack(fill="x", pady=(px(4), 0))
        self._w["firmware"] = fw

        light = tk.Frame(page, bg=CARD)
        light.pack(fill="x", padx=pad, pady=(px(10), 0))
        light_body = tk.Frame(light, bg=CARD)
        light_body.pack(fill="x", padx=px(12), pady=px(10))
        tk.Label(light_body, text="灯效", bg=CARD, fg=MUTED, anchor="w",
                 font=(UI_FONT, -fs(9))).pack(fill="x")

        modes = tk.Frame(light_body, bg=CARD)
        modes.pack(fill="x", pady=(px(6), 0))
        self._light_modes_row = modes
        for effect_id in (mouse.EFFECT_OFF, mouse.EFFECT_STATIC,
                          mouse.EFFECT_BREATHE, mouse.EFFECT_CYCLE):
            chip = tk.Label(modes, text=mouse.EFFECT_NAMES[effect_id], bg=CARD,
                            fg=MUTED, cursor="hand2", font=(UI_FONT, -fs(8)),
                            padx=px(10), pady=px(3))
            chip.pack(side="left", padx=(0, px(4)))
            chip.bind("<Button-1>", lambda _e, m=effect_id: self._on_light_mode(m))
            self._light_chips[effect_id] = chip

        colors = tk.Frame(light_body, bg=CARD)
        colors.pack(fill="x", pady=(px(8), 0))
        self._light_colors_row = colors
        for rgb in LIGHT_COLORS:
            dot = tk.Canvas(colors, width=px(18), height=px(18), bg=CARD,
                            highlightthickness=0, cursor="hand2")
            dot.pack(side="left", padx=(0, px(7)))
            dot.create_oval(px(2), px(2), px(16), px(16), fill=_hex(rgb),
                            outline="", tags=("body",))
            dot.bind("<Button-1>", lambda _e, c=rgb: self._on_light_color(c))
            self._light_dots.append((dot, rgb))

        bright = tk.Frame(light_body, bg=CARD)
        bright.pack(fill="x", pady=(px(8), 0))
        head = tk.Frame(bright, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text="流动速度", bg=CARD, fg=MUTED, anchor="w",
                 font=(UI_FONT, -fs(8))).pack(side="left")
        bright_value = tk.Label(head, text="", bg=CARD, fg=FG, anchor="e",
                                font=(UI_FONT, -fs(8)))
        bright_value.pack(side="right")
        slider = Slider(bright, width=px(296), height=px(20), minimum=1,
                        maximum=10, step=1, value=5,
                        command=lambda v: self._on_light_speed(v), bg=CARD,
                        track=TRACK, accent=COLOR_ACCENT)
        slider.pack(fill="x", pady=(px(4), 0))
        self._light_slider = slider
        self._light_slider_row = bright
        self._light_speed = None
        self._w["light_speed"] = bright_value

        light_note = tk.Label(light_body, text="读取中…", bg=CARD, fg=HINT,
                              anchor="w", justify="left", wraplength=px(288),
                              font=(UI_FONT, -fs(8)))
        light_note.pack(fill="x", pady=(px(8), 0))
        self._w["light_note"] = light_note

        buttons = tk.Frame(page, bg=BG)
        buttons.pack(fill="x", padx=pad, pady=(px(14), px(4)))
        back_btn = tk.Button(buttons, text="返回", command=self._on_back,
                             bg=CARD_HI, fg=FG, activebackground=TRACK,
                             activeforeground=FG, bd=0, relief="flat",
                             highlightthickness=0, cursor="hand2",
                             font=(UI_FONT, -fs(10)), padx=px(16), pady=px(6))
        back_btn.pack(side="left")
        refresh_btn = tk.Button(buttons, text="重新读取", command=self._on_refresh,
                                bg=BG, fg=MUTED, activebackground=BG,
                                activeforeground=FG, bd=0, relief="flat",
                                highlightthickness=0, cursor="hand2",
                                font=(UI_FONT, -fs(10)), padx=px(8), pady=px(6))
        refresh_btn.pack(side="left")
        self._hover_button(back_btn, CARD_HI, TRACK)
        self._hover_button(refresh_btn, BG, CARD)

        tk.Label(page, text="改动立刻写进鼠标，不需要 G HUB", bg=BG, fg=HINT,
                 font=(UI_FONT, -fs(8))).pack(pady=(0, px(10)))
        return page

    def _build_devices(self, root: tk.Tk) -> tk.Frame:
        px, fs = self._px, self._fs
        page = tk.Frame(root, bg=BG)

        pad = px(20)
        tk.Frame(page, bg=BG, width=px(360), height=1).pack()

        head = tk.Frame(page, bg=BG)
        head.pack(fill="x", padx=pad, pady=(px(16), 0))
        tk.Label(head, text="所有设备", bg=BG, fg=FG, anchor="w",
                 font=(UI_FONT, -fs(13))).pack(fill="x")
        count = tk.Label(head, text="", bg=BG, fg=MUTED, anchor="w",
                         font=(UI_FONT, -fs(9)))
        count.pack(fill="x", pady=(px(3), 0))
        self._w["count"] = count

        listing = tk.Frame(page, bg=BG)
        listing.pack(fill="both", expand=True, padx=pad, pady=(px(12), 0))
        self._w["list"] = listing

        buttons = tk.Frame(page, bg=BG)
        buttons.pack(fill="x", padx=pad, pady=(px(10), px(4)))
        back_btn = tk.Button(buttons, text="返回", command=self._on_back,
                             bg=CARD_HI, fg=FG, activebackground=TRACK,
                             activeforeground=FG, bd=0, relief="flat",
                             highlightthickness=0, cursor="hand2",
                             font=(UI_FONT, -fs(10)), padx=px(16), pady=px(6))
        back_btn.pack(side="left")
        refresh_btn = tk.Button(buttons, text="立即刷新", command=self._on_refresh,
                                bg=BG, fg=MUTED, activebackground=BG,
                                activeforeground=FG, bd=0, relief="flat",
                                highlightthickness=0, cursor="hand2",
                                font=(UI_FONT, -fs(10)), padx=px(8), pady=px(6))
        refresh_btn.pack(side="left")
        self._hover_button(back_btn, CARD_HI, TRACK)
        self._hover_button(refresh_btn, BG, CARD)

        tk.Label(page, text="点击一行即可切换托盘显示", bg=BG, fg=HINT,
                 font=(UI_FONT, -fs(8))).pack(pady=(0, px(10)))
        return page

    def _build_help(self, root: tk.Tk) -> tk.Frame:
        px, fs = self._px, self._fs
        page = tk.Frame(root, bg=BG)

        pad = px(20)
        tk.Frame(page, bg=BG, width=px(360), height=1).pack()

        head = tk.Frame(page, bg=BG)
        head.pack(fill="x", padx=pad, pady=(px(16), 0))
        tk.Label(head, text="使用说明", bg=BG, fg=FG, anchor="w",
                 font=(UI_FONT, -fs(13))).pack(fill="x")
        tk.Label(head, text="关闭窗口不影响托盘运行", bg=BG, fg=MUTED, anchor="w",
                 font=(UI_FONT, -fs(9))).pack(fill="x", pady=(px(3), 0))

        body = tk.Frame(page, bg=CARD)
        body.pack(fill="both", expand=True, padx=pad, pady=(px(12), 0))
        box = tk.Text(body, height=16, width=1, bg=CARD, fg=FG, bd=0,
                      highlightthickness=0,
                      wrap="word", font=(UI_FONT, -fs(9)),
                      padx=px(12), pady=px(10), spacing1=px(1), spacing3=px(3),
                      cursor="arrow", insertwidth=0, selectbackground=TRACK,
                      relief="flat")
        box.pack(fill="both", expand=True)

        def scroll(event) -> str:
            box.yview_scroll(-1 if event.delta > 0 else 1, "units")
            return "break"

        box.bind("<MouseWheel>", scroll)
        box.configure(state="disabled")
        self._w["help_box"] = box

        buttons = tk.Frame(page, bg=BG)
        buttons.pack(fill="x", padx=pad, pady=(px(12), px(4)))
        back = tk.Button(buttons, text="返回", command=self._on_back,
                         bg=CARD_HI, fg=FG, activebackground=TRACK,
                         activeforeground=FG, bd=0, relief="flat",
                         highlightthickness=0, cursor="hand2",
                         font=(UI_FONT, -fs(10)), padx=px(16), pady=px(6))
        back.pack(side="left")
        close = tk.Button(buttons, text="关闭窗口", command=self.close,
                          bg=BG, fg=MUTED, activebackground=BG,
                          activeforeground=FG, bd=0, relief="flat",
                          highlightthickness=0, cursor="hand2",
                          font=(UI_FONT, -fs(10)), padx=px(8), pady=px(6))
        close.pack(side="right")
        self._hover_button(back, CARD_HI, TRACK)
        self._hover_button(close, BG, CARD)
        return page

    def _hover_button(self, button: tk.Button, normal: str, hover: str) -> None:
        button.bind("<Enter>", lambda _e: button.configure(bg=hover), add="+")
        button.bind("<Leave>", lambda _e: button.configure(bg=normal), add="+")

    def _window_image(self, root: tk.Tk):
        from PIL import ImageTk

        photo = ImageTk.PhotoImage(self.app.render_icon())
        self._w["photo"] = photo  # keep a reference alive
        return photo

    # -- updates -----------------------------------------------------------
    def _apply(self, payload: dict) -> None:
        if not payload:
            return
        self._payload = payload
        self._apply_current_page()

    def _apply_detail(self, payload: dict) -> None:
        root = self._root
        px, fs = self._px, self._fs
        state = payload["state"]
        percent = state.percent
        accent = payload.get("accent") or MUTED

        self._w["name"].configure(text=state.label)
        kind = state.kind_text
        extra = payload.get("detail") or ""
        self._w["sub"].configure(text=f"{kind} · {extra}" if extra else kind)
        if root is not None:
            root.title(f"设备电量 · {percent}%" if percent is not None
                       else "设备电量")

        self._w["status"].configure(text=state.status_text,
                                    fg=accent if state.present else MUTED)
        bits = []
        if state.voltage_mv:
            bits.append(f"{state.voltage_mv} mV")
        if payload.get("updated"):
            bits.append("更新于 " + time.strftime("%H:%M:%S",
                                                time.localtime(payload["updated"])))
        if not state.present and state.detail:
            bits.append(state.detail)
        self._w["detail"].configure(text=" · ".join(bits))

        self._draw_gauge(percent, state.charging, state.present, accent)
        self._draw_chart(payload.get("history") or [], accent)

        self._toggles["low"].set(payload.get("notify_low", True))
        self._toggles["auto"].set(payload.get("autostart", False))
        self._paint_range()

    def _apply_mouse(self, payload: dict) -> None:
        # Poller snapshots carry no mouse section; keep whatever the page shows
        # instead of blanking the DPI and firmware every minute.
        data = payload.get("mouse")
        if not data:
            return
        sub = self._w.get("mouse_sub")
        if sub is not None:
            sub.configure(text=data.get("device") or "当前设备")

        dpi = data.get("dpi")
        self._dpi_current = dpi
        value = self._w.get("dpi_value")
        if value is not None:
            value.configure(text=str(dpi) if dpi else "--")
        if self._dpi_slider is not None and dpi:
            self._dpi_slider.set(dpi)
        self._paint_dpi()
        hint = self._w.get("dpi_hint")
        if hint is not None:
            hint.configure(text=data.get("note") or "松开滑块即写入鼠标")

        firmware = self._w.get("firmware")
        if firmware is not None:
            rows = sorted(data.get("firmware") or [], key=lambda r: bool(r.get("boot")))
            lines = [f"{row['name']}  {row['version']}"
                     + ("（引导程序）" if row.get("boot") else "")
                     for row in rows]
            firmware.configure(text="\n".join(lines) or "这台设备没有回报固件版本")

        note = self._w.get("light_note")
        light = data.get("lighting")
        self._light_enabled = bool(light)
        if light:
            mode = light.get("mode")
            self._light_mode = int(mode) if mode is not None else None
            color = light.get("color")
            self._light_color = tuple(color) if color else None
            self._light_speed = int(light.get("speed") or 5)
            if self._light_slider is not None:
                self._light_slider.set(self._light_speed)
            self._layout_light()
            self._paint_light()
        else:
            self._light_mode = None
            self._layout_light()
            self._paint_light()
        if note is not None:
            note.configure(text=(light or {}).get("note")
                           or data.get("lighting_note")
                           or "灯效只在这款鼠标支持时才会出现")

    def _fill_devices(self, payload: dict) -> None:
        px, fs = self._px, self._fs
        root = self._root
        devices = payload.get("devices") or []
        current = payload.get("current")
        if root is not None:
            root.title("设备电量 · 所有设备")

        if not devices:
            self._w["count"].configure(text="没有找到带电池的设备")
        else:
            self._w["count"].configure(text=f"共 {len(devices)} 个 · 点击一行切换")

        listing: tk.Frame = self._w["list"]
        for child in listing.winfo_children():
            child.destroy()
        for device in devices:
            self._device_row(listing, device, device.id == current)

    def _device_row(self, parent: tk.Frame, device, selected: bool) -> None:
        px, fs = self._px, self._fs
        accent = device.accent
        base = CARD_HI if selected else CARD
        percent = device.percent
        text = "--" if percent is None else f"{percent}%"

        row = tk.Frame(parent, bg=base, cursor="hand2")
        row.pack(fill="x", pady=(0, px(6)))
        inner = tk.Frame(row, bg=base, cursor="hand2")
        inner.pack(fill="x", padx=px(12), pady=px(9))

        value = tk.Label(inner, text=text, bg=base, fg=accent, cursor="hand2",
                         font=(NUM_FONT, -fs(15)))
        value.pack(side="right", padx=(px(8), 0))

        dot = tk.Canvas(inner, width=px(10), height=px(10), bg=base,
                        highlightthickness=0, bd=0, cursor="hand2")
        dot.create_oval(px(1), px(1), px(9), px(9), fill=accent, outline="")
        dot.pack(side="left", padx=(0, px(10)))

        block = tk.Frame(inner, bg=base, cursor="hand2")
        block.pack(side="left", fill="x", expand=True)
        title = tk.Label(block, text=device.label, bg=base, fg=FG, anchor="w",
                         cursor="hand2", font=(UI_FONT, -fs(10)),
                         wraplength=px(210), justify="left")
        title.pack(fill="x")
        note = tk.Label(block,
                        text=" · ".join(x for x in (device.kind_text,
                                                   device.transport_text,
                                                   device.status_text) if x),
                        bg=base, fg=MUTED, anchor="w", cursor="hand2",
                        font=(UI_FONT, -fs(8)))
        note.pack(fill="x", pady=(px(2), 0))

        device_id = device.id
        hot = _mix(base, FG, 0.07)
        widgets = (row, inner, value, dot, block, title, note)

        def choose(_event=None, target=device_id) -> None:
            self.app.select_device(target)
            self.open(PAGE_DETAIL)

        def paint(color: str) -> None:
            for widget in widgets:
                try:
                    widget.configure(bg=color)
                except tk.TclError:
                    pass

        def enter(_event=None) -> None:
            paint(hot)

        def leave(_event=None) -> None:
            paint(base)

        for widget in widgets:
            widget.bind("<Button-1>", choose)
            widget.bind("<Enter>", enter, add="+")
            widget.bind("<Leave>", leave, add="+")

    def _draw_gauge(self, percent, charging: bool, present: bool, accent: str) -> None:
        canvas: tk.Canvas = self._w["gauge"]
        canvas.delete("all")
        px, fs = self._px, self._fs
        size = px(196)
        edge = px(14)
        box = (edge, edge, size - edge, size - edge)
        width = px(13)

        canvas.create_arc(*box, start=90, extent=-359.9, style="arc",
                          outline=TRACK, width=width)
        if percent is not None:
            extent = -359.9 * max(0, min(100, percent)) / 100
            if extent < -0.5:
                canvas.create_arc(*box, start=90, extent=extent, style="arc",
                                  outline=accent, width=width)

        cx = cy = size / 2
        if percent is None:
            canvas.create_text(cx, cy - px(6), text="—", fill=MUTED,
                               font=(NUM_FONT, -fs(32)))
            canvas.create_text(cx, cy + px(24), text="未知" if present else "未连接",
                               fill=MUTED, font=(UI_FONT, -fs(9)))
            return

        canvas.create_text(cx, cy - px(10), text=f"{percent}", fill=accent,
                           font=(NUM_FONT, -fs(40)))
        canvas.create_text(cx, cy + px(20), text="%", fill=MUTED,
                           font=(UI_FONT, -fs(10)))
        if charging:
            bx, by = cx + px(34), cy + px(16)
            canvas.create_polygon(
                bx + px(5), by - px(11), bx - px(6), by + px(1), bx - px(1), by + px(1),
                bx - px(5), by + px(11), bx + px(7), by - px(2), bx + px(2), by - px(2),
                fill="#FFD54A", outline="")

    def _draw_chart(self, history: list, accent: str) -> None:
        canvas: tk.Canvas = self._w["chart"]
        canvas.delete("all")
        px, fs = self._px, self._fs
        w = int(canvas.winfo_reqwidth())
        h = int(canvas.winfo_reqheight())
        now = time.time()
        span = float(self._range)
        pts = [(ts, pct) for ts, pct in history if pct is not None and now - ts <= span]
        if len(pts) < 2:
            canvas.create_text(w / 2, h / 2, text="正在收集数据…", fill=HINT,
                               font=(UI_FONT, -fs(9)))
            return
        left, right = px(2), w - px(2)
        top, bottom = px(10), h - px(14)
        for level in (25, 50, 75):
            y = bottom - (bottom - top) * level / 100
            canvas.create_line(left, y, right, y, fill=TRACK,
                               dash=(px(1), px(4)) if level != 50 else None)
        canvas.create_text(right, bottom + px(9), text="现在", fill=HINT,
                           font=(UI_FONT, -fs(8)), anchor="e")
        canvas.create_text(left, bottom + px(9), text=RANGE_HINT.get(self._range, ""),
                           fill=HINT, font=(UI_FONT, -fs(8)), anchor="w")

        def coords(ts: float, pct: float) -> tuple[float, float]:
            x = left + (right - left) * max(0.0, min(1.0, 1 - (now - ts) / span))
            y = bottom - (bottom - top) * max(0, min(100, pct)) / 100
            return x, y

        points = [coords(ts, pct) for ts, pct in pts]
        flat: list[float] = []
        for x, y in points:
            flat.extend((x, y))
        canvas.create_polygon(points[0][0], bottom, *flat, points[-1][0], bottom,
                              fill=_mix(accent, CARD, 0.9), outline="")
        canvas.create_line(*flat, fill=accent, width=px(2), smooth=True,
                           capstyle="round", joinstyle="round")
        x, y = points[-1]
        canvas.create_oval(x - px(3), y - px(3), x + px(3), y + px(3),
                           fill=accent, outline=CARD)

    # -- actions -----------------------------------------------------------
    def _paint_range(self) -> None:
        for seconds, chip in self._range_chips.items():
            active = seconds == self._range
            chip.configure(bg=CARD_HI if active else CARD,
                           fg=FG if active else MUTED)

    def _on_range(self, seconds: int) -> None:
        if seconds == self._range:
            return
        self._range = seconds
        self._paint_range()
        payload = self._payload or {}
        self._draw_chart(payload.get("history") or [],
                         payload.get("accent") or MUTED)

    def _on_refresh(self) -> None:
        self.app.refresh_now()

    def _on_help(self) -> None:
        self.app.show_help()

    def _on_quit(self) -> None:
        self.app.quit_app()

    def _on_devices(self) -> None:
        self.open(PAGE_DEVICES)

    def _on_mouse(self) -> None:
        self.app.open_mouse()

    def _on_back(self) -> None:
        self.open(PAGE_DETAIL)

    def _on_dpi(self, dpi: int) -> None:
        dpi = int(dpi)
        if self._dpi_current and abs(dpi - self._dpi_current) < DPI_STEP:
            self._paint_dpi()
            return
        self._dpi_current = dpi
        value = self._w.get("dpi_value")
        if value is not None:
            value.configure(text=str(dpi))
        if self._dpi_slider is not None:
            self._dpi_slider.set(dpi)
        self._paint_dpi()
        self.app.set_dpi(dpi)

    def _paint_dpi(self) -> None:
        current = self._dpi_current
        for preset, chip in self._dpi_chips.items():
            active = current is not None and abs(current - preset) < DPI_STEP
            chip.configure(bg=CARD_HI if active else CARD,
                           fg=FG if active else MUTED)

    # -- lighting ----------------------------------------------------------
    def _on_light_mode(self, mode: int) -> None:
        if not self._light_enabled:
            return
        self._light_mode = int(mode)
        self._layout_light()
        self._paint_light()
        self.app.set_lighting(mode=int(mode), color=self._light_color,
                              speed=self._light_speed)

    def _on_light_color(self, rgb) -> None:
        if not self._light_enabled:
            return
        self._light_color = tuple(rgb)
        self._paint_light()
        self.app.set_lighting(color=tuple(rgb), speed=self._light_speed)

    def _on_light_speed(self, speed: int) -> None:
        if not self._light_enabled:
            return
        self._light_speed = int(speed)
        self._paint_light()
        self.app.set_lighting(speed=int(speed), color=self._light_color)

    def _layout_light(self) -> None:
        """Only the controls that matter for the chosen effect stay visible."""
        note = self._w.get("light_note")
        mode = self._light_mode
        rows = ((self._light_colors_row,
                 mode in (mouse.EFFECT_STATIC, mouse.EFFECT_BREATHE)),
                (self._light_slider_row,
                 mode in (mouse.EFFECT_BREATHE, mouse.EFFECT_CYCLE)))
        for row, wanted in rows:
            if row is None:
                continue
            shown = bool(row.winfo_manager())
            if wanted and not shown:
                row.pack(fill="x", pady=(self._px(8), 0), before=note)
            elif not wanted and shown:
                row.pack_forget()

    def _paint_light(self) -> None:
        px = self._px
        enabled = self._light_enabled
        for effect_id, chip in self._light_chips.items():
            active = enabled and self._light_mode == effect_id
            chip.configure(bg=CARD_HI if active else CARD,
                           fg=FG if active else MUTED)
        chosen = tuple(self._light_color) if self._light_color else None
        for dot, rgb in self._light_dots:
            dot.delete("ring")
            body = dot.find_withtag("body")
            if body:
                dot.itemconfigure(body[0], fill=_hex(rgb) if enabled
                                  else _mix(_hex(rgb), CARD, 0.7))
            if enabled and chosen == tuple(rgb) and body:
                dot.create_oval(px(1), px(1), px(17), px(17), outline=FG,
                                width=px(2), tags=("ring",))
        value = self._w.get("light_speed")
        if value is not None:
            speed = self._light_speed or 5
            period = max(100, 12000 // speed)
            value.configure(text=f"{period / 1000:.1f} 秒")

    def _on_low(self, value: bool) -> None:
        self.app.set_notify_low(bool(value))

    def _on_autostart(self, value: bool) -> None:
        self.app.set_autostart(bool(value))

    def _show_help(self, text: str) -> None:
        self._help_text = text
        box = self._w.get("help_box")
        if box is not None:
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("1.0", text)
            box.configure(state="disabled")
            box.yview_moveto(0)
        self.open(PAGE_HELP)

    # -- dpi ---------------------------------------------------------------
    @staticmethod
    def _system_scale() -> float:
        """Windows DPI scale for the primary display."""
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        user32.GetDpiForSystem.restype = ctypes.c_uint
        gdi32.GetDeviceCaps.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gdi32.GetDeviceCaps.restype = ctypes.c_int
        user32.GetDC.argtypes = [ctypes.c_void_p]
        user32.GetDC.restype = ctypes.c_void_p
        user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        try:
            dpi = user32.GetDpiForSystem()
            if dpi:
                return dpi / 96.0
        except Exception:
            pass
        try:
            hdc = user32.GetDC(None)
            dpi = gdi32.GetDeviceCaps(hdc, 88)  # LOGPIXELSX
            user32.ReleaseDC(None, hdc)
            if dpi:
                return dpi / 96.0
        except Exception:
            pass
        return 1.0
