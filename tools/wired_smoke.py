"""Check the wired-mouse paths that need no hardware: hot-plug rescan and de-dup."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gwp import battery as battery_module
from gwp.battery import BatteryState, MouseBattery

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"ok   {name}")
    else:
        failures.append(name)
        print(f"FAIL {name} {detail}")


def test_hotplug_rescan() -> None:
    """A new or vanished endpoint must trigger a fresh scan, an unchanged one must not."""
    endpoint = {"product_id": 0xC088, "short": b"short", "long": None}
    original = battery_module.enumerate_endpoints
    attached = [endpoint]                     # what Windows currently reports
    battery_module.enumerate_endpoints = lambda: list(attached)
    try:
        mouse = MouseBattery()
        scans: list[int] = []
        mouse._scan = lambda: (scans.append(1), [])[1]      # type: ignore[method-assign]

        mouse._endpoints = mouse._signature([endpoint])
        mouse._slots = [object()]
        mouse._refresh_slots()
        check("unchanged endpoints do not rescan", not scans, f"scans={len(scans)}")

        attached.clear()                      # the mouse is unplugged
        mouse._refresh_slots()
        check("pulling the cable triggers a rescan", len(scans) == 1, f"scans={len(scans)}")

        attached.append(endpoint)             # plugged back in
        mouse._refresh_slots()
        check("plugging the cable triggers a rescan", len(scans) == 2, f"scans={len(scans)}")
        mouse.close()
    finally:
        battery_module.enumerate_endpoints = original


def test_wired_wins() -> None:
    """The wired clone replaces the receiver entry of the same mouse."""
    receiver = BatteryState(present=True, percent=41, name="G Pro Wireless",
                            transport="receiver", key="49288:01")
    wired = BatteryState(present=True, percent=100, charging=True, name="G Pro Wireless",
                         transport="usb", key="49288:ff")
    keyboard = BatteryState(present=True, percent=100, name="Varmilo VD-1",
                            transport="bluetooth", key="bt:x")
    mouse = MouseBattery()
    merged = mouse._merge_wired([receiver, wired, keyboard])
    check("wired entry is kept", wired in merged)
    check("receiver clone is dropped", receiver not in merged)
    check("unrelated devices survive", keyboard in merged)
    check("no wired entry means no change",
          mouse._merge_wired([receiver, keyboard]) == [receiver, keyboard])


def test_where_text() -> None:
    wired = type("Slot", (), {"transport": "usb", "dev": 0xFF})()
    check("wired label", MouseBattery()._where(wired) == "有线连接", MouseBattery()._where(wired))


def test_charging_level() -> None:
    """A voltmeter-only device on the charger must not read a flat 100%."""
    mouse = MouseBattery()
    mouse._settle_level(BatteryState(name="G Pro Wireless", percent=62))
    check("discharge level is remembered", mouse._levels.get("G Pro Wireless") == 62)

    charging = BatteryState(name="G Pro Wireless", percent=100, charging=True,
                            detail="有线连接 · HID++ 0x1001")
    mouse._settle_level(charging)
    check("charger voltage shows the last level", charging.percent == 62,
          f"percent={charging.percent}")
    check("detail says so", "按上次读数" in charging.detail, charging.detail)

    fresh = BatteryState(name="Unknown Mouse", percent=100, charging=True)
    mouse._settle_level(fresh)
    check("no history keeps the raw reading", fresh.percent == 100, f"percent={fresh.percent}")

    real = BatteryState(name="G Pro Wireless", percent=45, charging=True)
    mouse._settle_level(real)
    check("a real percentage is left alone", real.percent == 45, f"percent={real.percent}")


def test_name_fallback() -> None:
    """A cable changes the device id; the remembered name still finds it."""
    from gwp.devices import pick

    receiver = BatteryState(present=True, percent=41, name="G Pro Wireless",
                            transport="receiver", key="50489:01")
    wired = BatteryState(present=True, percent=100, charging=True, name="G Pro Wireless",
                         transport="usb", key="49288:ff")
    devices = [
        type("D", (), {"id": "hidpp:50489:01", "name": "G Pro Wireless", "percent": 41})(),
        type("D", (), {"id": "hidpp:49288:ff", "name": "G Pro Wireless", "percent": 100})(),
        type("D", (), {"id": "bt:x", "name": "Varmilo VD-1", "percent": 30})(),
    ]
    found = pick(devices, "hidpp:50489:01", "G Pro Wireless")
    check("exact id wins", found.id == "hidpp:50489:01", found.id)
    # once the cable is in, only the wired entry survives (see _merge_wired)
    plugged = [d for d in devices if d.id != "hidpp:50489:01"]
    found = pick(plugged, "hidpp:50489:01", "G Pro Wireless")
    check("the name follows the mouse to its new id", found.id == "hidpp:49288:ff", found.id)
    found = pick(devices, None, None)
    check("auto mode still picks the emptiest", found.id == "bt:x", found.id)


test_hotplug_rescan()
test_wired_wins()
test_where_text()
test_charging_level()
test_name_fallback()
print("FAILED" if failures else "all wired checks passed")
sys.exit(1 if failures else 0)
