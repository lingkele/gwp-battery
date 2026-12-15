"""Logitech wireless mouse battery indicator for the Windows system tray."""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

import pystray
from PIL import Image, ImageDraw, ImageFont

from gwp.devices import DeviceMonitor, DeviceState, pick
from gwp.panel import Panel
from gwp.theme import level_color
from gwp import mouse

APP_NAME = "GProBattery"
APP_TITLE = "设备电量"
APP_VERSION = "1.3.0"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
CONFIG_FILE = CONFIG_DIR / "settings.json"
HISTORY_FILE = CONFIG_DIR / "history.json"
ERROR_LOG = CONFIG_DIR / "error.log"
HISTORY_KEEP_SECONDS = 2 * 24 * 3600

COLOR_GOOD = "#3DDC84"
COLOR_MID = "#FFB020"
COLOR_LOW = "#FF5A5A"
COLOR_IDLE = "#9AA0A6"

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\seguisb.ttf",
]

HELP_TEXT = (
    f"{APP_TITLE} {APP_VERSION}\n\n"
    "左键单击托盘图标打开面板，右键打开菜单。\n"
    "关掉窗口后程序仍在托盘运行。\n\n"
    "面板\n"
    "· 详情页显示当前设备的大号电量表盘、状态和最近电量曲线。\n"
    "· 曲线右上角可以切「1时 / 6时 / 24时」，看不同时间范围。\n"
    "· 「所有设备」页列出全部带电池的设备，点一行就切到它。\n"
    "· 「鼠标设置」页调指针速度（DPI）和灯效，改动立刻写进鼠标。\n"
    "· 灯效支持常亮/呼吸/循环，还能选颜色和速度；关掉窗口不留后台服务。\n"
    "· 「帮助」打开这一页，「立即刷新」马上重新读取一次。\n\n"
    "托盘\n"
    "· 右键菜单里可以直接切换要看哪个设备，图标显示的就是它。\n"
    "· 「开机自动启动」写入当前用户的启动项，无需管理员权限。\n"
    "· 图标在任务栏右下角；如果看不到，点任务栏的 ∧ 打开隐藏图标区，\n"
    "  把它拖到任务栏上即可常驻显示。\n\n"
    "设备来源\n"
    "· 罗技鼠标/键盘：直接读 Lightspeed / Bolt / Unifying 接收器，\n"
    "  或用 USB 线直连的型号（HID++ 协议）。\n"
    "· 插上充电线也会单独列出来，标成「有线连接」，充电时显示「充电中」。\n"
    "· 蓝牙键盘/鼠标（含非罗技品牌）：读 Windows 缓存的蓝牙电池服务。\n"
    "· 不需要安装 Logitech G HUB。"
)


def load_settings() -> dict:
    defaults = {"style": "percent", "notify_low": True, "poll": 60,
                "first_run_done": False, "selected": None,
                "selected_name": None, "lighting": {}}
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            defaults.update({k: v for k, v in data.items() if k in defaults})
    except (OSError, ValueError):
        pass
    return defaults


def save_settings(settings: dict) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def log_error(where: str, exc: BaseException) -> None:
    """Keep a small error log, so a silent tray failure can still be explained."""
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if ERROR_LOG.exists() and ERROR_LOG.stat().st_size > 64_000:
            ERROR_LOG.unlink()
        with ERROR_LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {where}: "
                         f"{type(exc).__name__}: {exc}\n")
            traceback.print_exc(file=handle)
    except Exception:  # noqa: BLE001 - logging must never break the app
        pass


def load_history() -> dict[str, list[tuple[float, int]]]:
    """Per-device ``[timestamp, percent]`` samples, stale ones dropped."""
    cutoff = time.time() - HISTORY_KEEP_SECONDS
    books: dict[str, list[tuple[float, int]]] = {}
    try:
        raw = json.loads(HISTORY_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return books
    if isinstance(raw, list):       # v1.1 wrote one unnamed device
        raw = {"": raw}
    if not isinstance(raw, dict):
        return books
    for key, items in raw.items():
        samples: list[tuple[float, int]] = []
        if isinstance(items, list):
            for item in items:
                try:
                    ts, pct = float(item[0]), int(item[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if ts >= cutoff and 0 <= pct <= 100:
                    samples.append((ts, pct))
        if samples:
            samples.sort(key=lambda sample: sample[0])
            books[str(key)] = samples
    return books


def save_history(books: dict[str, list[tuple[float, int]]]) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        payload = {key: [[round(ts, 1), pct] for ts, pct in samples[-2880:]]
                   for key, samples in books.items() if samples}
        HISTORY_FILE.write_text(json.dumps(payload), encoding="utf-8")
    except OSError:
        pass


def startup_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.exists() else Path(sys.executable)
    script = Path(__file__).resolve()
    return f'"{exe}" "{script}"'


def is_autostart_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, APP_NAME)
            return bool(value)
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, startup_command())
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def draw_text_icon(percent: int | None, charging: bool) -> Image.Image:
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    label = "--" if percent is None else str(percent)
    font_size = 46 if len(label) <= 2 else 36
    font = load_font(font_size)
    box = draw.textbbox((0, 0), label, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    pos = ((size - w) / 2 - box[0], (size - h) / 2 - box[1] - 2)
    color = level_color(percent)
    draw.text(pos, label, font=font, fill=color, stroke_width=3, stroke_fill="#101418")
    if charging:
        bx, by = 48, 44
        draw.polygon([(bx + 6, by), (bx - 2, by + 12), (bx + 4, by + 12),
                      (bx - 2, by + 24), (bx + 12, by + 8), (bx + 5, by + 8)],
                     fill="#FFD54A", outline="#101418")
    return img


def draw_battery_icon(percent: int | None, charging: bool) -> Image.Image:
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    left, top, right, bottom = 5, 14, 52, 50
    # dark rim + white rim so the glyph works on light and dark taskbars
    draw.rounded_rectangle([left - 2, top - 2, right + 2, bottom + 2], radius=9, fill="#101418")
    draw.rounded_rectangle([left, top, right, bottom], radius=7, outline="white", width=3)
    draw.rounded_rectangle([right + 3, 24, right + 9, 40], radius=2, fill="#101418")
    draw.rounded_rectangle([right + 3, 24, right + 8, 40], radius=2, fill="white")
    if percent is None:
        draw.line([(left + 14, (top + bottom) / 2), (right - 14, (top + bottom) / 2)],
                  fill=COLOR_IDLE, width=4)
        return img
    inner_left, inner_right = left + 5, right - 5
    fill_width = int((inner_right - inner_left) * max(0, min(100, percent)) / 100)
    if fill_width > 0:
        draw.rounded_rectangle([inner_left, top + 5, inner_left + fill_width, bottom - 5],
                               radius=3, fill=level_color(percent))
    if charging:
        bx, by = 40, 22
        draw.polygon([(bx + 6, by), (bx - 3, by + 12), (bx + 3, by + 12),
                      (bx - 3, by + 24), (bx + 12, by + 8), (bx + 5, by + 8)],
                     fill="#FFD54A", outline="#101418")
    return img


class TrayApp:
    def __init__(self):
        self.settings = load_settings()
        self.state = DeviceState(id="pending", detail="启动中", present=False)
        self.monitor = DeviceMonitor()
        self.monitor.set_levels(self.settings.get("levels") or {})
        self.devices: list[DeviceState] = []
        self.selected: str | None = self.settings.get("selected") or None
        self.selected_name: str | None = self.settings.get("selected_name") or None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._ready = False
        self._low_notified: set[str] = set()
        self._was_full: dict[str, bool] = {}
        self.history = load_history()
        self.history_writes = 0
        self.updated_at = 0.0
        self.panel = Panel(self)
        self.icon = pystray.Icon(APP_NAME, self._render(), APP_TITLE, menu=self._build_menu())

    # -- shared view of the current reading ---------------------------------
    def render_icon(self) -> Image.Image:
        return self._render()

    def snapshot(self) -> dict:
        """Everything the panel needs, safe to read from another thread."""
        state = self.state
        return {
            "state": state,
            "devices": list(self.devices),
            "current": state.id,
            "history": list(self.history.get(state.id) or []),
            "updated": self.updated_at,
            "detail": state.detail or "HID++",
            "accent": level_color(state.percent),
            "notify_low": bool(self.settings.get("notify_low", True)),
            "autostart": is_autostart_enabled(),
        }

    def mouse_handle(self):
        """Live HID++ handle for the selected device, when it is a Logitech mouse."""
        try:
            return self.monitor.handle(self.state.id)
        except Exception as exc:
            log_error("handle", exc)
            return None

    def mouse_payload(self) -> dict:
        """DPI, firmware and lighting for the settings page (does HID++ reads)."""
        state = self.state
        data: dict = {
            "device": state.label,
            "dpi": None,
            "dpi_default": None,
            "firmware": [],
            "note": "",
            "lighting": None,
            "lighting_note": "这款鼠标不通过 HID++ 暴露灯效",
        }
        handle = self.mouse_handle()
        if handle is None:
            data["note"] = "只有罗技鼠标支持这些设置"
            return data
        rx, dev = handle
        try:
            dpi = mouse.read_dpi(rx, dev)
        except Exception as exc:
            log_error("dpi", exc)
            dpi = None
        if dpi is not None:
            data["dpi"] = dpi.dpi
            data["dpi_default"] = dpi.default
            data["note"] = f"范围 {dpi.minimum}–{dpi.maximum}，默认 {dpi.default}"
        else:
            data["note"] = "这款设备不提供 DPI 设置"
        try:
            data["firmware"] = [
                {"name": fw.name or "固件", "version": fw.version, "boot": fw.kind == 1}
                for fw in mouse.read_firmware(rx, dev) if fw.kind in (0, 1)
            ]
        except Exception as exc:
            log_error("firmware", exc)
        try:
            data["lighting"] = self._describe_lighting(mouse.read_lighting(rx, dev),
                                                       self._lighting_key())
        except Exception as exc:
            log_error("lighting", exc)
        return data

    def _lighting_key(self) -> str:
        """One record per mouse, not per transport: cable and receiver differ."""
        return self.state.name or self.state.id

    def _wanted_lighting(self, device_id: str) -> dict:
        """Per-device LED settings; older files kept a single flat record."""
        store = self.settings.get("lighting") or {}
        if set(store) & {"mode", "color", "speed"}:
            store = {device_id: store}
        return dict(store.get(device_id) or {})

    def _describe_lighting(self, state, device_id: str) -> dict | None:
        """Turn the raw zone table into what the panel needs to draw."""
        zone = state.logo if state is not None else None
        if zone is None:
            return None
        wanted = self._wanted_lighting(device_id)
        mode = wanted.get("mode", mouse.EFFECT_STATIC)
        if zone.ordinal(mode) is None:
            mode = next((m for m in (mouse.EFFECT_STATIC, mouse.EFFECT_OFF)
                         if zone.ordinal(m) is not None), None)
        if mode is None:
            return None
        color = wanted.get("color") or list(zone.color or (0x00, 0x78, 0xD4))
        return {
            "zone": zone.index,
            "mode": int(mode),
            "color": [int(c) for c in color],
            "speed": int(wanted.get("speed") or 5),
            "effects": sorted(zone.effects),
            "note": "改动立刻生效；重插鼠标或切换配置后恢复出厂灯效",
        }

    def set_lighting(self, **changes) -> None:
        """Write one LED effect change; keys are mode, color and speed."""
        key = self._lighting_key()
        store = self.settings.get("lighting") or {}
        if set(store) & {"mode", "color", "speed"}:
            store = {key: store}
        store = dict(store)
        wanted = dict(store.get(key) or {})
        wanted.update({k: v for k, v in changes.items() if v is not None})
        store[key] = wanted
        self.settings["lighting"] = store
        save_settings(self.settings)
        handle = self.mouse_handle()
        if handle is not None:
            rx, dev = handle
            try:
                payload = self.mouse_payload()
            except Exception as exc:
                log_error("lighting_payload", exc)
                payload = {}
            light = payload.get("lighting")
            if light:
                speed = max(1, min(10, int(wanted.get("speed") or 5)))
                try:
                    mouse.write_lighting(rx, dev, light["zone"],
                                         int(wanted.get("mode", light["mode"])),
                                         tuple(light.get("color") or (0, 0, 0)),
                                         period=12000 // speed)
                except Exception as exc:
                    log_error("set_lighting", exc)
        self.panel.push(self.mouse_snapshot())

    def open_mouse(self) -> None:
        """Open the settings page with a freshly read payload."""
        self.panel.open(page="mouse")
        self.panel.push(self.mouse_snapshot())

    def mouse_snapshot(self) -> dict:
        payload = self.snapshot()
        payload["mouse"] = self.mouse_payload()
        return payload

    def set_dpi(self, dpi: int) -> None:
        handle = self.mouse_handle()
        if handle is None:
            return
        rx, dev = handle
        try:
            mouse.write_dpi(rx, dev, int(dpi))
        except Exception as exc:
            log_error("set_dpi", exc)
        self.panel.push(self.mouse_snapshot())

    def select_device(self, device_id: str | None) -> None:
        """Show this device in the icon and the detail page."""
        self.selected = device_id or None
        self.settings["selected"] = self.selected
        chosen = next((d for d in self.devices if d.id == self.selected), None)
        self.selected_name = chosen.name if chosen is not None else None
        self.settings["selected_name"] = self.selected_name
        save_settings(self.settings)
        current = pick(self.devices, self.selected, self.selected_name)
        if current is not None:
            self.state = current
        self._apply()
        self.panel.push(self.snapshot())

    def refresh_now(self) -> None:
        self._wake.set()

    def quit_app(self) -> None:
        self._stop.set()
        self._wake.set()
        save_history(self.history)
        try:
            self.monitor.close()
        except Exception:
            pass
        self.panel.stop()
        try:
            self.icon.stop()
        except Exception:
            pass

    def show_help(self) -> None:
        self.panel.show_help(HELP_TEXT)

    def set_notify_low(self, enabled: bool) -> None:
        self.settings["notify_low"] = bool(enabled)
        if enabled:
            self._low_notified.clear()
        save_settings(self.settings)
        self._refresh_menu()

    def set_autostart(self, enabled: bool) -> None:
        try:
            set_autostart(bool(enabled))
        except OSError:
            pass
        self._refresh_menu()

    def _refresh_menu(self) -> None:
        try:
            self.icon.update_menu()
        except Exception:
            pass

    # -- rendering ----------------------------------------------------------
    def _render(self) -> Image.Image:
        if self.settings.get("style") == "battery":
            return draw_battery_icon(self.state.percent, self.state.charging)
        return draw_text_icon(self.state.percent, self.state.charging)

    def _tooltip(self) -> str:
        state = self.state
        parts = [state.label, state.kind_text]
        if state.percent is not None:
            parts.append(f"{state.percent}%")
        parts.append(state.status_text)
        if state.voltage_mv:
            parts.append(f"{state.voltage_mv} mV")
        if len(self.devices) > 1:
            parts.append(f"共 {len(self.devices)} 个设备")
        return " · ".join(parts)

    def _status_line(self) -> str:
        state = self.state
        if state.percent is None:
            return f"{state.label}：{state.status_text}"
        return f"{state.label}：{state.percent}%  {state.status_text}"

    def _device_item_text(self, device: DeviceState) -> str:
        percent = "--" if device.percent is None else f"{device.percent}%"
        return f"{device.label}  {percent}"

    def _apply(self) -> None:
        if not self._ready:
            return
        try:
            self.icon.icon = self._render()
            self.icon.title = self._tooltip()
            self.icon.update_menu()
        except Exception:
            pass

    # -- polling ------------------------------------------------------------
    def _poll_forever(self):
        while not self._stop.is_set():
            try:
                devices = self.monitor.poll()
            except Exception as exc:  # never let the loop die
                log_error("poll", exc)
                devices = []
            try:
                self._on_devices(devices)
            except Exception as exc:
                log_error("apply", exc)
            delay = self._delay()
            self._wake.wait(delay)
            self._wake.clear()

    def _delay(self) -> float:
        if not self.state.present or self.state.percent is None:
            return 5.0
        if self.state.charging:
            return 15.0
        return float(self.settings.get("poll", 60))

    def _on_devices(self, devices: list[DeviceState]) -> None:
        self.devices = devices
        current = pick(devices, self.selected, self.selected_name)
        if (current is not None and self.selected and self.selected_name
                and current.name == self.selected_name
                and current.id != self.selected):
            # The id moved to another transport (a cable was plugged in), so
            # follow it instead of silently falling back to another device.
            self.selected = current.id
            self.settings["selected"] = current.id
            save_settings(self.settings)
            self._refresh_menu()
        if current is None:
            current = DeviceState(id="none", detail="没有找到带电池的设备", present=False)
        self.state = current
        self.updated_at = time.time()

        legacy = self.history.pop("", None)     # v1.1 samples had no device id
        if legacy and current.id not in self.history:
            self.history[current.id] = legacy

        self._record(devices)
        self._apply()
        self._check_alerts(current)
        levels = self.monitor.levels()
        if levels != (self.settings.get("levels") or {}):
            self.settings["levels"] = levels
            save_settings(self.settings)
        self.panel.push(self.snapshot())

    def _check_alerts(self, state: DeviceState) -> None:
        if not (state.present and state.percent is not None):
            return
        if self.settings.get("notify_low", True):
            if state.percent <= 15 and not state.charging and state.id not in self._low_notified:
                self._low_notified.add(state.id)
                self.notify(f"{state.label}电量只剩 {state.percent}%，该充电了", state.label)
            elif state.percent > 20 or state.charging:
                self._low_notified.discard(state.id)

        if state.full and not self._was_full.get(state.id, False):
            self.notify(f"{state.label}已充满", state.label)
        self._was_full[state.id] = state.full

    def _record(self, devices: list[DeviceState]) -> None:
        now = time.time()
        cutoff = now - HISTORY_KEEP_SECONDS
        touched = False
        for device in devices:
            if device.percent is None:
                continue
            samples = self.history.setdefault(device.id, [])
            if samples and now - samples[-1][0] < 20:
                samples[-1] = (now, device.percent)
            else:
                samples.append((now, device.percent))
            while samples and samples[0][0] < cutoff:
                samples.pop(0)
            touched = True
        if touched:
            self.history_writes += 1
            if self.history_writes % 5 == 0:
                save_history(self.history)

    def notify(self, message: str, title: str) -> None:
        try:
            self.icon.notify(message, title)
        except Exception:
            pass

    # -- menu actions -------------------------------------------------------
    def _refresh(self, icon=None, item=None):
        self._wake.set()

    def _set_style(self, style: str):
        self.settings["style"] = style
        save_settings(self.settings)
        self._apply()

    def _toggle_low(self, icon, item):
        self.set_notify_low(not self.settings.get("notify_low", True))

    def _toggle_autostart(self, icon, item):
        self.set_autostart(not is_autostart_enabled())

    def _open_panel(self, icon=None, item=None):
        self.panel.open()

    def _open_devices(self, icon=None, item=None):
        self.panel.open(page="devices")

    def _open_mouse(self, icon=None, item=None):
        self.open_mouse()

    def _help(self, icon, item):
        self.show_help()

    def _quit(self, icon, item):
        self.quit_app()

    def _build_menu(self) -> pystray.Menu:
        items = [
            pystray.MenuItem(lambda item: self._status_line(), None, enabled=False),
            pystray.MenuItem("打开面板", self._open_panel, default=True),
            pystray.MenuItem("所有设备…", self._open_devices),
            pystray.MenuItem("鼠标设置…", self._open_mouse),
        ]
        if len(self.devices) > 1:
            items.append(pystray.Menu.SEPARATOR)
            for device in self.devices:
                items.append(pystray.MenuItem(
                    lambda item, d=device: self._device_item_text(d),
                    lambda icon, item, d=device: self.select_device(d.id),
                    checked=lambda item, d=device: self.state.id == d.id,
                    radio=True))
        items += [
            pystray.MenuItem("立即刷新", self._refresh),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("显示百分比", lambda i, it: self._set_style("percent"),
                             checked=lambda item: self.settings.get("style") == "percent", radio=True),
            pystray.MenuItem("显示电池图标", lambda i, it: self._set_style("battery"),
                             checked=lambda item: self.settings.get("style") == "battery", radio=True),
            pystray.MenuItem("低电量提醒（≤15%）", self._toggle_low,
                             checked=lambda item: bool(self.settings.get("notify_low", True))),
            pystray.MenuItem("开机自动启动", self._toggle_autostart,
                             checked=lambda item: is_autostart_enabled()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("使用说明", self._help),
            pystray.MenuItem("退出", self._quit),
        ]
        return pystray.Menu(*items)

    def run(self):
        threading.Thread(target=self._poll_forever, daemon=True).start()
        self._wake.set()
        if not self.settings.get("first_run_done"):
            threading.Thread(target=self._first_run_hint, daemon=True).start()
        # Tk owns the main thread; pystray's own loop runs beside it.
        threading.Thread(
            target=self.icon.run, kwargs={"setup": self._on_icon_ready}, daemon=True
        ).start()
        self.panel.run()
        try:
            self.icon.stop()
        except Exception:
            pass

    def _on_icon_ready(self, icon):
        self._ready = True
        icon.visible = True
        self._apply()

    def _first_run_hint(self):
        time.sleep(2.0)
        self.notify("已在托盘运行。左键点击图标查看面板；看不到图标就点任务栏的 ∧ 把它拖出来。",
                    APP_TITLE)
        self.panel.open()
        self.settings["first_run_done"] = True
        save_settings(self.settings)


def single_instance() -> bool:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, "Local\\GProBatteryTray")
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def enable_dpi_awareness() -> None:
    """Crisp Tk text on scaled displays; harmless when already set."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main() -> int:
    if not single_instance():
        return 0
    enable_dpi_awareness()
    # Keep the startup entry pointing at wherever the app lives now.
    if is_autostart_enabled():
        try:
            set_autostart(True)
        except OSError:
            pass
    app = TrayApp()
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
