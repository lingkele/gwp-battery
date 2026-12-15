"""End-to-end lighting test through TrayApp.set_lighting (writes the real LED).

Restores the factory blue at the end, so the mouse is left as it was found.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gwp import mouse
from gwp.devices import DeviceMonitor

import app as tray_app


def read(app):
    handle = app.mouse_handle()
    if handle is None:
        raise SystemExit("no mouse handle")
    return mouse.read_lighting(*handle)


def main():
    app = tray_app.TrayApp()
    devices = app.monitor.poll()
    if not devices:
        raise SystemExit("no devices")
    app.selected = devices[0].id
    app.state = devices[0]
    handle = app.mouse_handle()
    if handle is None:
        raise SystemExit("selected device has no HID++ handle")
    print("device", app.state.label)

    state = read(app)
    print("zone", state.logo.index, "color", state.logo.color)
    original = state.logo.color or (0, 120, 212)

    app.set_lighting(mode=mouse.EFFECT_STATIC, color=(255, 0, 0), speed=5)
    time.sleep(0.3)
    print("after red", read(app).logo.color)

    app.set_lighting(mode=mouse.EFFECT_BREATHE, color=(61, 220, 132), speed=8)
    time.sleep(0.3)
    print("after breathe", read(app).logo.color)

    payload = app.mouse_payload()
    print("payload lighting", payload.get("lighting"))

    app.set_lighting(mode=mouse.EFFECT_STATIC, color=original, speed=5)
    time.sleep(0.3)
    print("restored", read(app).logo.color)
    app.monitor.close()


if __name__ == "__main__":
    main()
