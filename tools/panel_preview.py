"""Render the real panel with real device data and save a PNG of each page.

Usage: python tools/panel_preview.py detail out.png
       python tools/panel_preview.py devices out.png

The window is moved below the visible desktop before it is captured, so the
screenshot does not steal focus or cover whatever the user is doing.
"""
from __future__ import annotations

import sys
import threading
import time
import math
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gwp.devices import DeviceMonitor, DeviceState, pick  # noqa: E402
from gwp.panel import Panel  # noqa: E402
from tools import capture  # noqa: E402


class LiveApp:
    """The bits of TrayApp the panel talks to, backed by real hardware."""

    def __init__(self) -> None:
        self.monitor = DeviceMonitor()
        self.devices = self.monitor.poll()
        self.current = pick(self.devices, None)
        self.notify_low = True
        self.autostart = False
        self.updated = time.time()

    def snapshot(self) -> dict:
        state = self.current
        base = state.percent or 50
        history = []
        for step in range(180, 0, -1):          # one sample a minute over 1 h
            ts = self.updated - step * 20
            drift = 6 * (step / 180.0)          # the battery was fuller earlier
            wobble = 1.2 * math.sin(step / 7.0)
            history.append((ts, max(1, min(100, round(base + drift + wobble)))))
        return {
            "state": state,
            "devices": self.devices,
            "current": state.id,
            "history": history,
            "updated": self.updated,
            "detail": state.detail,
            "accent": state.accent,
            "notify_low": self.notify_low,
            "autostart": self.autostart,
        }

    def render_icon(self):
        from PIL import Image

        return Image.new("RGBA", (64, 64), (0, 0, 0, 0))

    def select_device(self, device_id):
        self.current = pick(self.devices, device_id)

    def refresh_now(self):
        pass

    def show_help(self):
        pass

    def quit_app(self):
        pass

    def set_notify_low(self, value):
        self.notify_low = bool(value)

    def set_autostart(self, value):
        self.autostart = bool(value)


class DemoApp(LiveApp):
    """Fixed sample data, so the README screenshots never depend on hardware."""

    def __init__(self) -> None:
        self.monitor = None
        self.devices = [
            DeviceState(id="hidpp:50489:01", name="G Pro Wireless Gaming Mouse",
                        kind="mouse", percent=62, voltage_mv=3860,
                        transport="receiver", detail="接收器 1 号位 · HID++ 0x1001"),
            DeviceState(id="bt:demo", name="Varmilo VD-1", kind="keyboard",
                        percent=87, transport="bluetooth",
                        detail="蓝牙 · Windows 电池服务"),
        ]
        self.current = self.devices[0]
        self.notify_low = True
        self.autostart = False
        self.updated = time.time()


def main() -> int:
    args = [a for a in sys.argv[1:] if a != "--demo"]
    demo = "--demo" in sys.argv[1:]
    page = args[0] if args else "detail"
    out = Path(args[1] if len(args) > 1 else f"panel-{page}.png")
    span = int(args[2]) if len(args) > 2 else 3600
    app = DemoApp() if demo else LiveApp()
    panel = Panel(app)
    panel._range = span

    def driver() -> None:
        try:
            time.sleep(0.8)
            if page == "help":
                from app import HELP_TEXT

                panel.show_help(HELP_TEXT)
            else:
                panel.push(app.snapshot())
                panel.open(page=page)
            time.sleep(1.6)
            handles = capture.find_windows("设备电量")
            if not handles:
                print("no window")
                return
            hwnd = max(handles, key=lambda h: capture.window_size(h)[0])
            capture.user32.SetWindowPos(hwnd, None, 100, 1500, 0, 0,
                                        capture.SWP_NOSIZE | capture.SWP_NOZORDER)
            time.sleep(0.5)
            image = capture.capture(hwnd)
            image.save(out)
            print(f"captured {image.size[0]}x{image.size[1]} -> {out}")
        except Exception as exc:  # noqa: BLE001 - a preview must never hang
            print(f"preview failed: {type(exc).__name__}: {exc}")
        finally:
            panel.stop()

    threading.Thread(target=driver, daemon=True).start()
    panel.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
