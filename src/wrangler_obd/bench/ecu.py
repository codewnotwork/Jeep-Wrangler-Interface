"""A pretend 2010 JK engine computer (7E0/7E8) for the bench.

Answers the requests a gauge sends with values you control. Its starting
point is what the real truck answered on the 2026-12-12 survey drive (cold
start, the 41 Mode 01 readings it supports and nothing else), then warmed up
to a steady idle so the gauge has normal-looking numbers to work with.
Change any reading while the bench runs (``set rpm 2000``).

It copies the truck's quirks that matter to a gauge: no MAF sensor (the
truck is speed-density), the manufacturer items (service 22) only answer
after a ``3E 01`` wake-up, and ``3E 00`` is refused.
"""

from __future__ import annotations

from ..pids import PIDS
from ..simulator import DEFAULT_VIN, _encode, _encode_dtc

ENGINE_REQUEST = 0x7E0
ENGINE_REPLY = 0x7E8

#: Mode 01 answers from the truck's survey (2026-12-12, cold start). Raw data bytes.
TRUCK_MODE01: dict[int, str] = {
    0x01: "0007E500", 0x03: "0101", 0x04: "6B", 0x05: "2C", 0x06: "80", 0x07: "89", 0x08: "80",
    0x09: "87", 0x0B: "25", 0x0C: "108C", 0x0D: "04", 0x0E: "A6", 0x0F: "2A", 0x11: "26",
    0x13: "33", 0x14: "B880", 0x15: "B4FF", 0x18: "B080", 0x19: "B4FF", 0x1C: "01", 0x1F: "0030",
    0x21: "0000", 0x2C: "00", 0x2D: "80", 0x2E: "00", 0x2F: "E0", 0x30: "A6", 0x31: "FFFF",
    0x33: "62", 0x3C: "09EC", 0x3D: "09EC", 0x41: "0004E5E5", 0x42: "3809", 0x43: "0065",
    0x44: "8000", 0x45: "12", 0x46: "2C", 0x47: "2C", 0x49: "28", 0x4A: "00", 0x4C: "13",
}

#: Warm, settled idle in Park: what the bench starts at.
WARM_IDLE: dict[str, float] = {
    "rpm": 690, "speed": 0, "coolant_temp": 90, "intake_temp": 30, "engine_load": 30, "map": 31,
    "timing_advance": 14, "stft_b1": 0.8, "stft_b2": -0.8, "ltft_b1": 3.9, "ltft_b2": 3.1,
    "module_voltage": 14.1, "ambient_temp": 10, "fuel_level": 60, "run_time": 600,
}

#: Manufacturer items (service 22) the truck answers after a wake-up. Raw data bytes.
TRUCK_MODE22: dict[int, str] = {
    0xB010: "2162",  # transmission fluid temperature candidate (warm idle, 12/10 live session)
    0x0329: "1D",    # A/C high-side pressure candidate (x14 kPa)
}

KEY_BY_PID = {p.pid: k for k, p in PIDS.items()}
PID_BY_KEY = {k: p.pid for k, p in PIDS.items()}


def _bitmap(base: int, ids: set[int]) -> bytes:
    bits = 0
    for i in ids:
        if base < i <= base + 0x20:
            bits |= 1 << (32 - (i - base))
    if any(i > base + 0x20 for i in ids):
        bits |= 1
    return bits.to_bytes(4, "big")


class FakeEcu:
    def __init__(self) -> None:
        self.mode01: dict[int, bytes] = {pid: bytes.fromhex(h) for pid, h in TRUCK_MODE01.items()}
        self.mode22: dict[int, bytes] = {ident: bytes.fromhex(h) for ident, h in TRUCK_MODE22.items()}
        self.stored: list[str] = []
        self.pending: list[str] = []
        self.woken = False
        self.vin = DEFAULT_VIN
        for key, value in WARM_IDLE.items():
            self.set(key, value)

    # -- changing what it reports ------------------------------------------------
    def set(self, key: str, value: float) -> bytes:
        """Set a Mode 01 reading by its name (``rpm``, ``coolant_temp`` in °C, ...)."""
        pid = PID_BY_KEY.get(key)
        if pid is None:
            raise KeyError(f"unknown reading {key!r}; try one of: {', '.join(sorted(PID_BY_KEY))}")
        if pid not in self.mode01:
            raise KeyError(f"the truck does not report {key} (PID {pid:02X}), so the bench does not either")
        self.mode01[pid] = bytes(_encode(key, value))
        if pid == 0x01:
            self._update_status()
        return self.mode01[pid]

    def set_raw(self, service: int, ident: int, data: bytes) -> None:
        if service == 0x01:
            self.mode01[ident] = data
        elif service == 0x22:
            self.mode22[ident] = data
        else:
            raise KeyError("raw values are for services 01 and 22")

    def set_codes(self, stored: list[str], pending: list[str] | None = None) -> None:
        self.stored = list(stored)
        if pending is not None:
            self.pending = list(pending)
        self._update_status()

    def _update_status(self) -> None:
        status = bytearray(self.mode01.get(0x01, b"\x00\x07\xe5\x00"))
        status[0] = (0x80 if self.stored else 0) | min(len(self.stored), 0x7F)
        self.mode01[0x01] = bytes(status)

    def values(self) -> dict[str, float]:
        """What the bench is reporting now, decoded the way this tool decodes the truck."""
        out = {}
        for pid, data in sorted(self.mode01.items()):
            key = KEY_BY_PID.get(pid)
            if key:
                out[key] = round(PIDS[key].decode(list(data)), 2)
        return out

    # -- answering -------------------------------------------------------------
    def answer(self, request: bytes, functional: bool) -> bytes | None:
        """The reply payload to one request, or None for no reply at all."""
        if not request:
            return None
        sid = request[0]
        if sid == 0x01:
            return self._mode01(request[1:], functional)
        if sid in (0x03, 0x07):
            codes = self.stored if sid == 0x03 else self.pending
            out = bytearray([sid + 0x40, len(codes)])
            for c in codes:
                out += bytes(_encode_dtc(c))
            return bytes(out)
        if sid == 0x0A:
            return bytes([0x4A, 0])
        if sid == 0x04:
            self.set_codes([], [])
            return bytes([0x44])
        if sid == 0x09:
            return self._mode09(request[1:])
        if sid == 0x3E:
            sub = request[1] if len(request) > 1 else 0
            if functional:
                return None
            if sub == 0x01:
                self.woken = True
                return bytes([0x7E, 0x01])
            return bytes([0x7F, 0x3E, 0x12])  # like the truck: only 3E 01
        if sid == 0x22 and len(request) >= 3:
            if functional:
                return None
            if not self.woken:
                return bytes([0x7F, 0x22, 0x12])
            ident = (request[1] << 8) | request[2]
            data = self.mode22.get(ident)
            return bytes([0x62, request[1], request[2], *data]) if data is not None else bytes([0x7F, 0x22, 0x31])
        if functional:
            return None
        return bytes([0x7F, sid, 0x11])  # service not supported

    def _mode01(self, pids: bytes, functional: bool) -> bytes | None:
        out = bytearray([0x41])
        for pid in pids[:6]:
            if pid % 0x20 == 0:
                bitmap = _bitmap(pid, set(self.mode01))
                if pid and not any(pid < p <= pid + 0x20 for p in self.mode01):
                    continue
                out += bytes([pid]) + bitmap
            elif pid in self.mode01:
                out += bytes([pid]) + self.mode01[pid]
        if len(out) == 1:
            return None if functional else bytes([0x7F, 0x01, 0x12])
        return bytes(out)

    def _mode09(self, rest: bytes) -> bytes | None:
        info = rest[0] if rest else 0
        if info == 0x00:
            return bytes([0x49, 0x00]) + _bitmap(0, {0x02})
        if info == 0x02:
            return bytes([0x49, 0x02, 0x01]) + self.vin.encode("ascii")
        return None
