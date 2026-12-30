"""A fake ELM327 + 2010 JK 3.8L PCM, so everything runs without the Jeep.

It speaks the same text protocol as a real adapter, so the driver code
under test is exactly the code that talks to the truck.
"""

from __future__ import annotations

import math
import random
import time
from typing import Callable

from . import vehicles
from .pids import PIDS

DEFAULT_VIN = "1J4AA2D10AL000000"  # placeholder JK-style VIN, not a real vehicle


class SimulatedVehicle:
    """Generates plausible engine values that change over time."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, seed: int | None = None) -> None:
        self._clock = clock
        self._t0 = clock()
        self._rng = random.Random(seed)
        self.stored_dtcs = ["P0456"]
        self.pending_dtcs = ["P0171"]
        self.permanent_dtcs = ["P0456"]
        self.mil_on = True
        # Monitors this truck has (PID 01 byte C) and which are still incomplete (byte D).
        self.monitors_available = 0x65  # catalyst, evap, O2 sensor, O2 heater
        self.monitors_incomplete = 0x00
        # Freeze frame captured when P0456 set: warm engine at a steady cruise.
        self.freeze_dtc: str | None = "P0456"
        self.freeze_values: dict[str, float] = {
            "engine_load": 38, "coolant_temp": 91, "stft_b1": 1.6, "ltft_b1": 5.5,
            "stft_b2": -0.8, "ltft_b2": 2.3, "map": 48, "rpm": 1850, "speed": 72,
            "intake_temp": 27, "throttle": 22,
        }
        # Mode 06 on-board test results: (monitor id, test id, unit/scaling id, value, min, max).
        self.test_results: list[tuple[int, int, int, int, int, int]] = [
            (0x01, 0x01, 0x0B, 610, 0, 800),      # O2 B1S1 rich-to-lean threshold voltage
            (0x21, 0x80, 0x20, 115, 0, 192),      # catalyst B1 ratio
            (0x22, 0x80, 0x20, 98, 0, 192),       # catalyst B2 ratio
            (0x3C, 0x80, 0xFE, 0xFFEC, 0x8000, 0xFFD8),  # EVAP 0.020" leak: failing
            (0xA1, 0x0C, 0x24, 3, 0, 65535),      # misfire, all cylinders, this drive cycle
            (0xA2, 0x0B, 0x24, 0, 0, 65535),
            (0xA2, 0x0C, 0x24, 0, 0, 65535),
            (0xA3, 0x0C, 0x24, 3, 0, 65535),      # cylinder 2 has a few misfires
            (0xA4, 0x0C, 0x24, 0, 0, 65535),
            (0xA5, 0x0C, 0x24, 0, 0, 65535),
            (0xA6, 0x0C, 0x24, 0, 0, 65535),
            (0xA7, 0x0C, 0x24, 0, 0, 65535),
        ]

    #: Seconds after start that the engine is cranked; None means it is already running.
    #: Before that the key is on with the engine off; cranking takes ``CRANK_S``.
    start_engine_at: float | None = None
    CRANK_S = 1.2

    def elapsed(self) -> float:
        return self._clock() - self._t0

    def engine_state(self) -> str:
        if self.start_engine_at is None:
            return "running"
        t = self.elapsed()
        if t < self.start_engine_at:
            return "off"
        return "cranking" if t < self.start_engine_at + self.CRANK_S else "running"

    def port_voltage(self) -> float:
        state = self.engine_state()
        if state == "off":
            return 12.55
        if state == "cranking":
            return 10.4 + 0.3 * math.sin(self.elapsed() * 20)
        return self.values()["module_voltage"] - 0.1

    #: An idle stumble: every STUMBLE_EVERY seconds cylinder 2 misfires briefly.
    STUMBLE_EVERY = 7.0
    STUMBLE_LENGTH = 0.4
    stumble = True

    def stumbling(self) -> bool:
        return self.stumble and 3.0 <= self.elapsed() % self.STUMBLE_EVERY < 3.0 + self.STUMBLE_LENGTH

    def new_misfires(self) -> int:
        """Misfires counted since start: one per stumble."""
        if not self.stumble or self.elapsed() < 3.0:
            return 0
        return int((self.elapsed() - 3.0) // self.STUMBLE_EVERY) + 1

    def values(self) -> dict[str, float]:
        t = self.elapsed()
        jitter = self._rng.uniform
        miss = self.stumbling()
        # Idle for 20 s, then a gentle repeating drive cycle.
        driving = max(0.0, math.sin((t - 20) / 15)) if t > 20 else 0.0
        rpm = 680 + driving * 1800 + jitter(-8, 8) - (45 if miss else 0)
        speed = driving * 80
        throttle = 14 + driving * 35
        coolant = min(96.0, 20 + t * 0.6)
        return {
            "engine_load": 22 + driving * 45,
            "coolant_temp": coolant,
            "stft_b1": jitter(-3, 3),
            "ltft_b1": 6.3,  # slightly lean, matches the pending P0171
            "stft_b2": jitter(-3, 3),
            "ltft_b2": 2.3,
            "map": 32 + driving * 50,
            "rpm": rpm,
            "speed": speed,
            "timing_advance": 12 + driving * 18,
            "intake_temp": 24,
            "maf": 3.2 + driving * 30,
            "throttle": throttle,
            "o2_b1s1": 0.45 + 0.4 * math.sin(t * 3),
            "o2_b1s2": 0.65,
            "o2_b2s1": 0.12 if miss else 0.45 + 0.4 * math.sin(t * 3 + 1),  # unburned oxygen reads lean
            "o2_b2s2": 0.66,
            "run_time": t,
            "fuel_level": 61,
            "baro": 99,
            "module_voltage": 14.2 + jitter(-0.05, 0.05),
            "ambient_temp": 18,
            "egr_cmd": 0.0 if driving < 0.2 else 12.0,
            "egr_err": 0.0,
            # Purge valve opens for a second just before each stumble.
            "evap_purge": 30.0 if self.stumble and 2.0 <= t % self.STUMBLE_EVERY < 3.4 else 8.0,
            "cat_temp_b1": min(520.0, 20 + t * 4),
            "cat_temp_b2": min(505.0, 20 + t * 4),
            "load_abs": 18 + driving * 40,
            "lambda_cmd": 1.0,
            "throttle_relative": throttle - 14,
            "throttle_b": throttle,
            "throttle_commanded": throttle,
            # Pedal sensors read 15% at rest. The stock map is soft at tip-in:
            # throttle opens with the square of pedal travel.
            "pedal_d": 15 + 65 * math.sqrt(driving),
            "pedal_e": (15 + 65 * math.sqrt(driving)) / 2,
            "dist_mil_on": 42,
            "warmups_since_clear": 12,
            # The JK answers this one with 0xFFFF, its "not available" value.
            "dist_since_clear": 65535,
        } if self.engine_state() == "running" else self._engine_off_values(t)

    def _engine_off_values(self, t: float) -> dict[str, float]:
        cranking = self.engine_state() == "cranking"
        return {
            "rpm": 180.0 if cranking else 0.0, "speed": 0.0, "coolant_temp": 20.0, "intake_temp": 18,
            "engine_load": 0.0, "map": 60 if cranking else 99, "baro": 99, "throttle": 14, "maf": 0.5 if cranking else 0.0,
            "run_time": 0, "fuel_level": 61, "module_voltage": self.port_voltage() + 0.1, "ambient_temp": 18,
            "ltft_b1": 6.3, "ltft_b2": 2.3, "stft_b1": 0.0, "stft_b2": 0.0, "pedal_d": 15, "pedal_e": 7.5,
            "dist_mil_on": 42, "warmups_since_clear": 12, "dist_since_clear": 65535,
        }


def simulated_gear(speed_kmh: float) -> int:
    """The simulator's made-up gear (1-4) for a hidden item: by speed, like a 4-speed automatic."""
    return 1 if speed_kmh < 25 else 2 if speed_kmh < 45 else 3 if speed_kmh < 65 else 4


def _encode(key: str, value: float) -> list[int]:
    """Inverse of the decoders in pids.py."""
    clamp = lambda v, hi=255: max(0, min(hi, int(round(v))))  # noqa: E731
    word = lambda v: [clamp(v, 0xFFFF) >> 8, clamp(v, 0xFFFF) & 0xFF]  # noqa: E731
    if key in ("engine_load", "throttle", "fuel_level", "egr_cmd", "evap_purge") or key.startswith(("throttle_", "pedal_")):
        return [clamp(value * 255 / 100)]
    if key in ("coolant_temp", "intake_temp", "ambient_temp"):
        return [clamp(value + 40)]
    if key.startswith("cat_temp"):
        return word((value + 40) * 10)
    if key == "load_abs":
        return word(value * 255 / 100)
    if key == "lambda_cmd":
        return word(value * 32768)
    if key.startswith(("stft", "ltft")) or key == "egr_err":
        return [clamp(value * 128 / 100 + 128)]
    if key in ("map", "speed", "baro"):
        return [clamp(value)]
    if key == "rpm":
        return word(value * 4)
    if key == "timing_advance":
        return [clamp((value + 64) * 2)]
    if key == "maf":
        return word(value * 100)
    if key.startswith("o2_"):
        return [clamp(value * 200), 0x80]
    if key in ("run_time", "dist_mil_on", "dist_since_clear"):
        return word(value)
    if key == "warmups_since_clear":
        return [clamp(value)]
    if key == "module_voltage":
        return word(value * 1000)
    raise KeyError(key)


def _encode_dtc(code: str) -> list[int]:
    system = "PCBU".index(code[0])
    a = (system << 6) | (int(code[1]) << 4) | int(code[2], 16)
    return [a, int(code[3:5], 16)]


CR = "\r"


class SimulatedTransport:
    """Implements the Transport protocol on top of a SimulatedVehicle."""

    simulated = True  #: what is read through this is invented: reports say so (``report.data_source``)

    def __init__(self, vehicle: SimulatedVehicle | None = None) -> None:
        self.vehicle = vehicle or SimulatedVehicle()
        self.echo = True
        self.spaces = True
        self.ignition_on = True
        #: Mimic an adapter whose automatic protocol search fails on this truck.
        self.auto_search_fails = False
        self.protocol = "0"
        #: Whether several readings can be asked for in one request (up to six, as CAN allows).
        self.takes_groups = True
        self._pending = b""
        self.header = 0x7DF
        self.headers = False
        #: Frames the simulated modules broadcast to each other, shown by ATMA.
        self.bus_frames = ["1A0 08 00 12 34 56 78 9A BC", "2C2 00 00 05 7D", "1A0 08 00 12 34 56 78 9A BD"]
        #: Modules that answer diagnostic requests (request id -> reply id). The transmission
        #: computer sits where the active vehicle profile says (7E1 Jeep, 7E2 Trax).
        self.trans = vehicles.current().transmission
        self.modules = {0x7E0: 0x7E8, self.trans: self.trans + 8, 0x740: 0x748, 0x241: 0x641}
        #: The adapter's reply filter (ATCRA); None: automatic (request + 8).
        self.cra: int | None = None
        self._supported = {p.pid for p in PIDS.values()} | {0x01, 0x03}
        #: Modules woken with tester present (3E 01) since the last adapter reset.
        self.woken: set[int] = set()

    # Transport protocol --------------------------------------------------

    def write(self, data: bytes) -> None:
        cmd = data.decode("ascii").strip().upper().replace(" ", "")
        reply = self._handle(cmd)
        if len(cmd) % 2 and cmd[:2] in ("01", "1A", "21", "22") and "\r0:" in reply:
            # Like the OBDLink on the Jeep: the last digit counts frames, not answers.
            reply = "\r".join(reply.split("\r")[: 1 + int(cmd[-1], 16)])
        out = (cmd + "\r" if self.echo else "") + reply + "\r\r>"
        self._pending = out.encode("ascii")

    def read_until_prompt(self, timeout: float) -> bytes:
        data, self._pending = self._pending, b""
        return data

    def read_for(self, seconds: float) -> bytes:
        """While monitoring (ATMA): the bus traffic."""
        self._pending = b""
        return (CR.join(self.bus_frames) + CR).encode("ascii")

    def close(self) -> None:
        pass

    # Command handling ----------------------------------------------------

    def _hex(self, data: list[int]) -> str:
        sep = " " if self.spaces else ""
        return sep.join(f"{b:02X}" for b in data)

    def _multiframe(self, data: list[int]) -> str:
        lines = [f"{len(data):03X}"]
        first, rest = data[:6], data[6:]
        lines.append("0:" + self._hex(first))
        idx = 1
        while rest:
            lines.append(f"{idx % 16:X}:" + self._hex(rest[:7]))
            rest = rest[7:]
            idx += 1
        return "\r".join(lines)

    def _reply(self, data: list[int]) -> str:
        if self.headers:  # only single frames are shown with their header here
            data = data[:7]
            sep = " " if self.spaces else ""
            return f"{self.modules.get(self.header, 0x7E8):03X}{sep}" + self._hex([len(data), *data])
        return self._hex(data) if len(data) <= 7 else self._multiframe(data)

    def _handle(self, cmd: str) -> str:
        if cmd.startswith("AT"):
            return self._at(cmd[2:])
        if not self.ignition_on or (self.auto_search_fails and self.protocol == "0"):
            return "UNABLE TO CONNECT"
        try:
            mode = int(cmd[:2], 16)
        except ValueError:
            return "?"
        v = self.vehicle
        if mode in (0x21, 0x22):
            return self._manufacturer_data(mode, cmd[2:])
        if mode in (0x3E, 0x1A):
            if self.header not in self.modules or self.header == 0x7E1:
                return "NO DATA"  # like the truck: nothing answers at 7E1
            if mode == 0x3E:
                if cmd[2:4] == "01":
                    self.woken.add(self.header)
                    return self._reply([0x7E, 0x01])
                if self.header == 0x7E0:
                    return self._reply([0x7F, 0x3E, 0x12])  # like the truck: only 3E 01
                return self._reply([0x7E, 0x00])
            return self._reply([0x5A, int(cmd[2:4], 16), 0x31, 0x32, 0x33])
        if mode == 0x01 and len(cmd) % 2:
            cmd = cmd[:-1]  # trailing digit: number of replies to wait for
        if mode == 0x01 and 6 <= len(cmd) <= 14:
            if not self.takes_groups:
                return "NO DATA"
            answers = [self._current(int(cmd[i:i + 2], 16)) for i in range(2, len(cmd), 2)]
            data = [b for a in answers if a for b in a]
            return self._reply([0x41, *data]) if data else "NO DATA"
        if mode == 0x01 and len(cmd) == 4:
            pid = int(cmd[2:4], 16)
            if pid % 0x20 == 0:
                bitmap = 0
                for p in self._supported:
                    if pid < p <= pid + 0x20:
                        bitmap |= 1 << (32 - (p - pid))
                if pid + 0x20 in self._supported or any(p > pid + 0x20 for p in self._supported):
                    bitmap |= 1
                if pid and not any(pid < p <= pid + 0x20 for p in self._supported):
                    return "NO DATA"
                return self._reply([0x41, pid, *bitmap.to_bytes(4, "big")])
            if pid == 0x01:
                a = (0x80 if v.mil_on else 0) | len(v.stored_dtcs)
                return self._reply([0x41, 0x01, a, 0x07, v.monitors_available, v.monitors_incomplete])
            data = self._current(pid)
            return self._reply([0x41, *data]) if data else "NO DATA"
        if mode in (0x03, 0x07, 0x0A):
            codes = {0x03: v.stored_dtcs, 0x07: v.pending_dtcs, 0x0A: v.permanent_dtcs}[mode]
            payload = [mode + 0x40, len(codes)]
            for c in codes:
                payload += _encode_dtc(c)
            return self._reply(payload)
        if mode == 0x04:
            v.stored_dtcs, v.pending_dtcs = [], []
            v.mil_on = False
            v.freeze_dtc, v.freeze_values = None, {}
            v.monitors_incomplete = v.monitors_available
            v.test_results = []
            return "44"
        if mode == 0x02 and len(cmd) == 6:
            return self._freeze_frame(int(cmd[2:4], 16))
        if mode == 0x06 and len(cmd) == 4:
            return self._test_results(int(cmd[2:4], 16))
        if cmd == "0902":
            return self._reply([0x49, 0x02, 0x01, *DEFAULT_VIN.encode("ascii")])
        return "NO DATA"

    def _current(self, pid: int) -> list[int] | None:
        """One mode 01 reading as it stands in a reply: its number, then its bytes."""
        now = self.vehicle.values()
        if pid == 0x03:
            return [0x03, 0x02 if now["coolant_temp"] > 40 else 0x01, 0x00]
        key = next((k for k, p in PIDS.items() if p.pid == pid), None)
        if key not in now:
            return None  # engine off: the PCM leaves some readings out
        return [pid, *_encode(key, now[key])]

    @staticmethod
    def _bitmap(base: int, ids: set[int]) -> list[int] | None:
        """4-byte "supported" bitmap for ``base``, or None if nothing is at or above it."""
        bitmap = 0
        for i in ids:
            if base < i <= base + 0x20:
                bitmap |= 1 << (32 - (i - base))
        if any(i > base + 0x20 for i in ids):
            bitmap |= 1
        if base and not bitmap:
            return None
        return list(bitmap.to_bytes(4, "big"))

    def _freeze_frame(self, pid: int) -> str:
        v = self.vehicle
        ids = {PIDS[k].pid for k in v.freeze_values} | ({0x02} if v.freeze_dtc else set())
        if pid % 0x20 == 0:
            bitmap = self._bitmap(pid, ids)
            return self._reply([0x42, pid, 0x00, *bitmap]) if bitmap else "NO DATA"
        if pid == 0x02:
            return self._reply([0x42, 0x02, 0x00, *(_encode_dtc(v.freeze_dtc) if v.freeze_dtc else [0, 0])])
        for key, value in v.freeze_values.items():
            if PIDS[key].pid == pid:
                return self._reply([0x42, pid, 0x00, *_encode(key, value)])
        return "NO DATA"

    def _test_results(self, mid: int) -> str:
        results = self.vehicle.test_results
        if mid % 0x20 == 0:
            bitmap = self._bitmap(mid, {r[0] for r in results})
            return self._reply([0x46, mid, *bitmap]) if bitmap else "NO DATA"
        payload = [0x46]
        for m, tid, uas, value, lo, hi in results:
            if m == mid:
                if m in (0xA1, 0xA3) and tid == 0x0C:
                    value += self.vehicle.new_misfires()
                payload += [m, tid, uas, value >> 8, value & 0xFF, lo >> 8, lo & 0xFF, hi >> 8, hi & 0xFF]
        return self._reply(payload) if len(payload) > 1 else "NO DATA"

    def _manufacturer_data(self, service: int, rest: str) -> str:
        """Manufacturer data laid out like the OBDb Wrangler JK signal set.

        Enough to exercise ``scan`` and ``extras``. Whether a real 2010 truck
        answers these is not known until it is tried.
        """
        digits = 2 if service == 0x21 else 4
        if len(rest) == digits + 1:
            rest = rest[:digits]  # trailing digit: number of replies to wait for
        if len(rest) != digits:
            return "?"
        ident = int(rest, 16)
        v = self.vehicle
        coolant = v.values()["coolant_temp"]
        items: dict[tuple[int, int, int], list[int]] = {
            # Transmission fluid temperature is byte 11, offset 50.
            (0x7E1, 0x21, 0x30): [0] * 11 + [int(coolant * 0.9) + 50],
            (0x7E1, 0x21, 0x31): [0x03],                               # something that does not change
            (0x7E1, 0x22, 0x04FE): [int(coolant * 0.9) + 40],
            # Trax (GM 6-speed): transmission fluid temperature at 7E2, 22 1940, one byte minus 40.
            (0x7E2, 0x22, 0x1940): [int(coolant * 0.9) + 40],
            # Engine oil temperature is byte 7: value * 9/5 - 83 °F.
            (0x7E0, 0x21, 0x2D): [0] * 7 + [int((coolant * 1.8 + 32 + 83) * 5 / 9)],
            (0x7E0, 0x22, 0x022A): [69],                               # oil pressure, 40 psi
            (0x7E0, 0x22, 0x0200): [0x00, 0x02],                       # start of a block
            (0x7E0, 0x22, 0x9E20): [0x12, 0x34],                       # a setting that never changes
            (0x740, 0x22, 0x1200): [0x01],                             # start of a block
            (0x740, 0x22, 0x1234): [int(coolant) + 40],                # a body module item
            # Laid out like the 12/15 drive (OBDb set): fuel mass cyl 1 /64, injector raw count,
            # odometer x 8.192 mi, fine MAP /5 kPa.
            # The fuel mass follows the manifold pressure (32 kPa at idle).
            (0x7E0, 0x22, 0x0255): list(round(0x03F4 * v.values()["map"] / 32).to_bytes(2, "big")),
            (0x7E0, 0x22, 0x0234): [0x02, 0x45],
            (0x7E0, 0x22, 0x043B): [0x33, 0xC5],
            (0x7E0, 0x22, 0x0174): [0x00, 0xBE],
            # Trax tire pressure, front left: kPa x 16, from the tire module (asked at 241, answers on 641).
            (0x241, 0x22, 0x5005): list(round(230 * 16).to_bytes(2, "big")),
        }
        if self.header == 0x241 and self.cra != 0x641:
            return "NO DATA"  # the answer comes on 641: an adapter listening on 249 never sees it
        if self.header == 0x7E0 and service == 0x22 and ident >> 8 == 0xB0:
            # The B0xx block (live readings) like the truck: only after a wake-up (3E 01).
            # B010 is the transmission fluid temperature, two bytes on a 12-count grid: raw / 64 = °F
            # (provisional on the truck). The fluid trails the coolant a little.
            if self.header not in self.woken:
                return self._reply([0x7F, service, 0x12])
            items[(0x7E0, 0x22, 0xB000)] = [0x54]
            fluid_f = (coolant - 2) * 9 / 5 + 32
            items[(0x7E0, 0x22, 0xB010)] = list((12 * round(fluid_f * 64 / 12)).to_bytes(2, "big"))
            # Made-up hidden items for the decoder (decoder.py) to find; not known on the truck.
            now = v.values()
            items[(0x7E0, 0x22, 0xB012)] = list(max(0, int(now["rpm"] * 4)).to_bytes(2, "big"))  # rpm x 4
            items[(0x7E0, 0x22, 0xB013)] = list(round(now["speed"] / 1.609344 * 128).to_bytes(2, "big"))  # mph x 128
            items[(0x7E0, 0x22, 0xB015)] = [simulated_gear(now["speed"])]
            items[(0x7E0, 0x22, 0xB028)] = list((-200).to_bytes(2, "big", signed=True))  # converter slip, rpm
        data = items.get((self.header, service, ident))
        if data is None:
            if self.header == 0x740 and service == 0x21:
                return self._reply([0x7F, service, 0x11])  # service not supported
            return self._reply([0x7F, service, 0x31]) if self.header in (0x7E0, self.trans, 0x740) else "NO DATA"
        return self._reply([service + 0x40, *bytes.fromhex(rest), *data])

    def _at(self, cmd: str) -> str:
        if cmd in ("Z", "WS"):
            self.echo, self.spaces = True, True
            self.header = 0x7DF
            self.cra = None
            return "\r\rELM327 v1.5"
        if cmd == "I":
            return "ELM327 v1.5"
        if cmd == "D":
            return "OK"
        if cmd in ("E0", "E1"):
            self.echo = cmd == "E1"
            return "OK"
        if cmd in ("S0", "S1"):
            self.spaces = cmd == "S1"
            return "OK"
        if cmd.startswith("SH"):
            self.header = int(cmd[2:], 16)
            return "OK"
        if cmd.startswith("SP"):
            self.protocol = cmd[2:].lstrip("A") or "0"
            return "OK"
        if cmd in ("H0", "H1"):
            self.headers = cmd == "H1"
            return "OK"
        if cmd.startswith("CRA"):
            self.cra = int(cmd[3:], 16) if cmd[3:] else None
            return "OK"
        if cmd in ("L0", "L1") or cmd.startswith(("ST", "CRA", "CF", "CM", "FCS")):
            return "OK"
        if cmd == "DPN":
            return "A6"
        if cmd == "RV":
            return f"{self.vehicle.port_voltage():.1f}V"
        return "?"
