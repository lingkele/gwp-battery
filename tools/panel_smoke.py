"""Smoke test for the panel lifecycle: open, hide, reopen, devices page, stop.

Runs the real Panel on the main thread with a stub app, so it exercises the
queue, the show/hide pump, the page switch and the shutdown path without
touching hardware.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gwp.devices import DeviceState  # noqa: E402
from gwp.panel import Panel  # noqa: E402


class StubApp:
    def __init__(self) -> None:
        self.devices = [
            DeviceState(id="hidpp:50489:01", name="G Pro Wireless Gaming Mouse",
                        kind="mouse", percent=62, charging=False, voltage_mv=3870,
                        present=True, transport="receiver",
                        detail="接收器 1 号位 · HID++ 0x1001"),
            DeviceState(id="bt:BTHLE\\DEV_F1551F37BD9A", name="Varmilo VD-1",
                        kind="keyboard", percent=100, charging=False,
                        present=True, transport="bluetooth",
                        detail="蓝牙 · Windows 电池服务"),
        ]
        self.current = self.devices[0]
        self.notify_low = True
        self.autostart = False
        self.calls: list[str] = []

    def snapshot(self) -> dict:
        state = self.current
        return {
            "state": state,
            "devices": self.devices,
            "current": state.id,
            "history": [(time.time() - 60 * i, 60 + i % 5) for i in range(30)],
            "updated": time.time(),
            "detail": state.detail,
            "accent": state.accent,
            "notify_low": self.notify_low,
            "autostart": self.autostart,
        }

    def render_icon(self):
        from PIL import Image

        return Image.new("RGBA", (64, 64), (0, 0, 0, 0))

    def select_device(self, device_id: str | None) -> None:
        for device in self.devices:
            if device.id == device_id:
                self.current = device
        self.calls.append(f"select={device_id}")

    def refresh_now(self) -> None:
        self.calls.append("refresh")

    def show_help(self) -> None:
        self.calls.append("help")

    def quit_app(self) -> None:
        self.calls.append("quit")

    def set_notify_low(self, value: bool) -> None:
        self.notify_low = value
        self.calls.append(f"notify_low={value}")

    def set_autostart(self, value: bool) -> None:
        self.autostart = value
        self.calls.append(f"autostart={value}")

    def mouse_payload(self) -> dict:
        return {
            "device": self.current.label,
            "dpi": 1600,
            "dpi_default": 800,
            "firmware": [{"name": "MPM", "version": "2.0.38", "boot": False},
                         {"name": "BOT", "version": "2.0.38", "boot": True}],
            "note": "范围 100-16000，默认 800",
            "lighting": {
                "zone": 1,
                "mode": 10,
                "color": [61, 220, 132],
                "speed": 8,
                "effects": [0, 1, 3, 10],
                "note": "改动立刻生效",
            },
        }

    def set_lighting(self, **changes) -> None:
        self.calls.append("lighting=" + ",".join(sorted(changes)))


def main() -> int:
    app = StubApp()
    panel = Panel(app)
    results: list[tuple[str, bool]] = []

    def driver() -> None:
        time.sleep(1.0)
        panel.push(app.snapshot())
        time.sleep(0.5)
        panel.open()
        time.sleep(1.2)
        results.append(("opened", panel._visible))
        results.append(("detail page", panel._page == "detail"))

        panel.open(page="devices")
        time.sleep(1.0)
        results.append(("devices page", panel._page == "devices" and panel._visible))

        mouse = app.snapshot()
        mouse["mouse"] = app.mouse_payload()
        panel.push(mouse)
        panel.open(page="mouse")
        time.sleep(1.2)
        results.append(("mouse page", panel._page == "mouse"
                        and panel._light_enabled and panel._light_mode == 10))

        # Clicking a colour dot and a mode chip must reach the app's setter.
        from gwp.panel import LIGHT_COLORS

        panel._light_dots[0][0].event_generate("<Button-1>", x=9, y=9)
        time.sleep(0.4)
        results.append(("colour click", panel._light_color == LIGHT_COLORS[0]
                        and "lighting=color,speed" in app.calls))
        panel._light_chips[0x01].event_generate("<Button-1>", x=5, y=5)
        time.sleep(0.4)
        results.append(("mode click", panel._light_mode == 0x01
                        and "lighting=color,mode,speed" in app.calls))

        panel.close()
        time.sleep(0.8)
        results.append(("hidden", not panel._visible))
        panel.open()
        time.sleep(1.0)
        results.append(("reopened", panel._visible))
        panel.close()
        time.sleep(0.6)
        panel.stop()

    threading.Thread(target=driver, daemon=True).start()
    started = time.time()
    panel.run()
    elapsed = time.time() - started

    ok = all(passed for _, passed in results) and len(results) == 8 and elapsed < 20
    for name, passed in results:
        print(f"{'ok  ' if passed else 'FAIL'} {name}")
    print(f"{'ok  ' if elapsed < 20 else 'FAIL'} stopped after {elapsed:.1f}s")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
