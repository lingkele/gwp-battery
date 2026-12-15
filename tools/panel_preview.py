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
import os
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

    def mouse_payload(self) -> dict:
        from gwp import mouse

        data = {"device": self.current.label, "dpi": None, "dpi_default": None,
                "firmware": [], "note": "这款设备不提供 DPI 设置",
                "lighting_note": "这款鼠标不通过 HID++ 暴露灯效"}
        handle = self.monitor.handle(self.current.id)
        if handle is None:
            return data
        rx, dev = handle
        dpi = mouse.read_dpi(rx, dev)
        if dpi is not None:
            data["dpi"] = dpi.dpi
            data["dpi_default"] = dpi.default
            data["note"] = f"范围 {dpi.minimum}–{dpi.maximum}，默认 {dpi.default}"
        data["firmware"] = [
            {"name": fw.name or "固件", "version": fw.version, "boot": fw.kind == 1}
            for fw in mouse.read_firmware(rx, dev) if fw.kind in (0, 1)
        ]
        state = mouse.read_lighting(rx, dev)
        zone = state.logo if state is not None else None
        if zone is not None:
            data["lighting"] = {
                "zone": zone.index,
                "mode": mouse.EFFECT_STATIC,
                "color": list(zone.color or (0, 120, 212)),
                "speed": 5,
                "effects": sorted(zone.effects),
                "note": "改动立刻生效；重插鼠标或切换配置后恢复出厂灯效",
            }
        return data

    def set_lighting(self, **changes) -> None:
        from gwp import mouse

        handle = self.monitor.handle(self.current.id)
        if handle is None:
            return
        rx, dev = handle
        state = mouse.read_lighting(rx, dev)
        zone = state.logo if state is not None else None
        if zone is None:
            return
        speed = max(1, min(10, int(changes.get("speed") or 5)))
        mouse.write_lighting(rx, dev, zone.index,
                             int(changes.get("mode") or mouse.EFFECT_STATIC),
                             tuple(changes.get("color") or zone.color or (0, 120, 212)),
                             period=12000 // speed)

    def set_dpi(self, dpi: int) -> None:
        from gwp import mouse

        handle = self.monitor.handle(self.current.id)
        if handle is not None:
            mouse.write_dpi(handle[0], handle[1], int(dpi))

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
        self.dpi = 1600

    def mouse_payload(self) -> dict:
        return {
            "device": "G Pro Wireless Gaming Mouse",
            "dpi": self.dpi,
            "dpi_default": 800,
            "firmware": [{"name": "MPM", "version": "2.0.38", "boot": False},
                         {"name": "BOT", "version": "2.0.38", "boot": True}],
            "note": "范围 100–16000，默认 800",
            "lighting": {
                "zone": 1,
                "mode": int(os.environ.get("GWP_PREVIEW_LIGHT", "1")),
                "color": [0, 120, 212],
                "speed": 5,
                "effects": [0, 1, 3, 10],
                "note": "改动立刻生效；重插鼠标或切换配置后恢复出厂灯效",
            },
            "lighting_note": "灯效只在这款鼠标支持时才会出现",
        }

    def set_lighting(self, **changes) -> None:
        pass

    def open_mouse(self) -> None:
        pass

    def set_dpi(self, dpi: int) -> None:
        self.dpi = int(dpi)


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
                payload = app.snapshot()
                if page == "mouse":
                    payload["mouse"] = app.mouse_payload()
                panel.push(payload)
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
