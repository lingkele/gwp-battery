"""Mouse settings that go beyond the battery: DPI, firmware and LED effects.

Everything here takes an already-open :class:`gwp.hidpp.Receiver` plus a device
index, so it shares the poller's handle instead of opening a second one. The
functions are plain request/response helpers; nothing is cached, because the
mouse can change its own state (onboard profile switch, G HUB running, ...).
"""
from __future__ import annotations

from dataclasses import dataclass

from gwp.hidpp import Receiver

ADJUSTABLE_DPI = 0x2201
DEVICE_FW_VERSION = 0x0003
COLOR_LED_EFFECTS = 0x8070

DPI_MIN = 100
DPI_MAX = 16000
DPI_STEP = 50

# Effect ids from the LIGHTSYNC feature; the wire carries the zone's own
# ordinal for an effect, which is why read_lighting() maps id -> ordinal.
EFFECT_OFF = 0x00
EFFECT_STATIC = 0x01
EFFECT_CYCLE = 0x03
EFFECT_BREATHE = 0x0A

EFFECT_NAMES = {
    EFFECT_OFF: "关闭",
    EFFECT_STATIC: "常亮",
    EFFECT_BREATHE: "呼吸",
    EFFECT_CYCLE: "循环",
}


@dataclass
class Firmware:
    """One firmware entity, e.g. the mouse firmware or its bootloader."""

    kind: int
    name: str
    version: str
    active: bool = True

    @property
    def label(self) -> str:
        return f"{self.name} {self.version}".strip()


@dataclass
class DpiState:
    sensor: int = 0
    dpi: int = 0
    default: int = 0
    sensors: int = 1
    minimum: int = DPI_MIN
    maximum: int = DPI_MAX
    step: int = DPI_STEP

    @property
    def percent(self) -> float:
        span = max(1, self.maximum - self.minimum)
        return (self.dpi - self.minimum) / span


def _be(high: int, low: int) -> int:
    return (high << 8) | low


def supports_dpi(receiver: Receiver, dev: int) -> bool:
    return receiver.feature_index(ADJUSTABLE_DPI, dev) is not None


def read_dpi(receiver: Receiver, dev: int) -> DpiState | None:
    """Current and default DPI of sensor 0 (the only sensor these mice have)."""
    index = receiver.feature_index(ADJUSTABLE_DPI, dev)
    if not index:
        return None
    count = receiver.call(index, 0x00, dev=dev)
    sensors = count[4] if count and len(count) > 4 else 1
    reply = receiver.call(index, 0x02, 0x00, dev=dev)
    if not reply or len(reply) < 9:
        return None
    dpi = _be(reply[5], reply[6])
    default = _be(reply[7], reply[8])
    if dpi <= 0:
        return None
    return DpiState(sensor=0, dpi=dpi, default=default, sensors=sensors)


def write_dpi(receiver: Receiver, dev: int, dpi: int) -> bool:
    """Set the DPI of sensor 0; the mouse clamps to its own range."""
    index = receiver.feature_index(ADJUSTABLE_DPI, dev)
    if not index:
        return False
    dpi = max(DPI_MIN, min(DPI_MAX, int(round(dpi / DPI_STEP) * DPI_STEP)))
    reply = receiver.call(index, 0x03, 0x00, (dpi >> 8) & 0xFF, dpi & 0xFF, dev=dev)
    return reply is not None


def _ascii(raw) -> str:
    return "".join(chr(c) for c in raw if 32 <= c < 127).strip()


def read_firmware(receiver: Receiver, dev: int) -> list[Firmware]:
    """Firmware entities; kind 0 is the running firmware, 1 the bootloader."""
    index = receiver.feature_index(DEVICE_FW_VERSION, dev)
    if not index:
        return []
    head = receiver.call(index, 0x00, dev=dev)
    if not head or len(head) < 5:
        return []
    found: list[Firmware] = []
    for entity in range(min(head[4], 4)):
        reply = receiver.call(index, 0x01, entity, dev=dev)
        if not reply or len(reply) < 12:
            continue
        kind = reply[4]
        # Four bytes from offset 5 look like a name, but the fourth one carries
        # other bits on this mouse ("BOTt", "MPM\x15"), so only three are text.
        name = _ascii(reply[5:8])
        version = f"{reply[9]}.{reply[10]}.{reply[11]}"
        found.append(Firmware(kind=kind, name=name, version=version,
                              active=kind == 0))
    return found


@dataclass
class LightingZone:
    """One addressable LED zone and the effects its firmware offers."""

    index: int
    location: int
    effects: dict[int, int]                 # effect id -> ordinal on the wire
    color: tuple[int, int, int] | None = None

    @property
    def is_logo(self) -> bool:
        return self.location == 2

    def ordinal(self, effect_id: int) -> int | None:
        return self.effects.get(effect_id)


@dataclass
class LightingState:
    zones: list[LightingZone]
    software: int | None = None             # raw getSwControl byte

    @property
    def logo(self) -> LightingZone | None:
        for zone in self.zones:
            if zone.is_logo:
                return zone
        return self.zones[0] if self.zones else None


def read_lighting(receiver: Receiver, dev: int) -> LightingState | None:
    """Zones, their effect tables and the current colour of each zone."""
    index = receiver.feature_index(COLOR_LED_EFFECTS, dev)
    if not index:
        return None
    info = receiver.call(index, 0x00, dev=dev)
    if not info or len(info) < 5:
        return None
    zones: list[LightingZone] = []
    for zone in range(min(info[4], 4)):
        zone_info = receiver.call(index, 0x01, zone, 0xFF, 0x00, dev=dev)
        if not zone_info or len(zone_info) < 8:
            continue
        location = _be(zone_info[5], zone_info[6])
        count = zone_info[7]
        effects: dict[int, int] = {}
        for ordinal in range(min(count, 8)):
            effect = receiver.call(index, 0x02, zone, ordinal, dev=dev)
            if not effect or len(effect) < 8:
                continue
            effects[_be(effect[6], effect[7])] = ordinal
        color = None
        current = receiver.call(index, 0x0C, zone, dev=dev)
        if current and len(current) >= 8:
            color = (current[5], current[6], current[7])
        zones.append(LightingZone(index=zone, location=location,
                                  effects=effects, color=color))
    switch = receiver.call(index, 0x07, dev=dev)
    return LightingState(zones=zones, software=switch[4] if switch else None)


def claim_lighting(receiver: Receiver, dev: int, software: bool = True) -> bool:
    """Ask the firmware to let the host drive the LEDs (or hand them back)."""
    index = receiver.feature_index(COLOR_LED_EFFECTS, dev)
    if not index:
        return False
    return receiver.call(index, 0x08, 1 if software else 0, 0x01, dev=dev) is not None


def write_lighting(receiver: Receiver, dev: int, zone: int, effect_id: int,
                   color: tuple[int, int, int] = (0x3D, 0xDC, 0x84),
                   period: int = 3000, brightness: int = 100,
                   state: LightingState | None = None) -> bool:
    """Replace the effect of one zone; False when the firmware refuses.

    The wire format is one long report: zone, effect ordinal, ten parameter
    bytes, a persistence byte and two pad bytes. It is sent with persistence 0
    (RAM only), so a reconnect or a profile switch restores the profile's own
    lighting and the caller has to apply the effect again.
    """
    index = receiver.feature_index(COLOR_LED_EFFECTS, dev)
    if not index:
        return False
    state = state or read_lighting(receiver, dev)
    if state is None:
        return False
    target = next((z for z in state.zones if z.index == zone), None)
    if target is None:
        return False
    ordinal = target.ordinal(effect_id)
    if ordinal is None:
        return False
    red, green, blue = (max(0, min(255, int(c))) for c in color)
    period = max(100, min(20000, int(period)))
    brightness = max(0, min(100, int(brightness)))
    params = [0] * 10
    if effect_id == EFFECT_STATIC:
        params[0:4] = [red, green, blue, 0x02]      # 0x02 tells the LED not to fade
    elif effect_id == EFFECT_BREATHE:
        params[0:3] = [red, green, blue]
        params[3:5] = [(period >> 8) & 0xFF, period & 0xFF]
        params[5] = 0x00                            # sine waveform
        params[6] = brightness
    elif effect_id == EFFECT_CYCLE:
        params[5:7] = [(period >> 8) & 0xFF, period & 0xFF]
        params[7] = brightness
    payload = [zone, ordinal, *params, 0x00]
    return receiver.call_long(index, 0x03, *payload, dev=dev) is not None
