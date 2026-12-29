"""Manufacturer readings to try, beyond the standard OBD-II set.

The identifiers and decodings come from the community-maintained OBDb
signal sets, licensed CC BY-SA 4.0:

* Jeep: https://github.com/OBDb/Jeep-Wrangler-JK and https://github.com/OBDb/Jeep-Wrangler
* Chevrolet Trax: https://github.com/OBDb/Chevrolet-Trax

(OBDb asks to be contacted at obdb@clutch.engineering before the data goes into a product.)
Those sets cover many engines and years, and their own test data shows some trucks
rejecting some items, so each one is only a candidate: it is asked for once, and
reported only if the vehicle answers. Where an entry differs from the published set
(byte count, scale), the comment says what the truck really sent.

Mark an entry ``confirmed=True`` once it has been checked on the truck
against something independent (an infrared thermometer, a gauge, a scan tool).

Each vehicle profile (``vehicles.py``) has its own list: ``EXTRAS`` is the
Jeep's, ``TRAX`` the Chevy Trax's, and ``active()`` gives the one in use.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Sequence

from . import vehicles
from .elm327 import ENGINE, TRANSMISSION, Elm327, ElmError
from .transport import TransportError


@dataclass(frozen=True)
class Extra:
    key: str
    name: str
    module: int
    service: int
    ident: int
    byte: int          #: index of the first data byte
    nbytes: int
    scale: float
    offset: float
    unit: str
    low: float         #: answers outside low..high are treated as "not this reading"
    high: float
    confirmed: bool = False
    signed: bool = False   #: two's complement (a slip that can go negative)
    #: Read on every Nth pass of a drive. Each read costs a request (plus a module switch),
    #: so only what is needed often (fuel mass, for mpg) is read often.
    #: At 4 to 6 passes a second: 5 is about once a second, SLOWLY about every 5 s, RARELY once a minute.
    every: int = 5
    #: Where the module answers from, when not request + 8 (GM's tire module: 241 -> 641).
    reply: int | None = None

    def decode(self, data: Sequence[int]) -> float | None:
        if len(data) < self.byte + self.nbytes:
            return None
        raw = int.from_bytes(bytes(data[self.byte : self.byte + self.nbytes]), "big", signed=self.signed)
        value = raw * self.scale + self.offset
        return value if self.low <= value <= self.high else None


SLOWLY, RARELY = 25, 300  #: ``Extra.every`` for temperatures, and for what hardly changes in a drive

#: A module that was sent tester present this recently still answers its own items.
WAKE_EVERY_S = 2.0

_F = 5.0 / 9.0  # the set gives some temperatures in °F; they are stored here in °C

EXTRAS = [
    # Found on Bryan's 2010 (live session 2026-12-10): answers only after a wake-up (3E 01),
    # tracks coolant with a lag. Scale PROVISIONAL: both bytes / 64 = °F fits 134 °F at the end
    # of a long warm session (0x2162) and 101 °F 7.5 min after a cold start (0x1943). Stored in
    # °C like every reading (raw = °F x 64). A cold-soak key-on reading near the outside air
    # temperature confirms it (see checks.trans_temp).
    Extra("trans_temp_b010", "Transmission fluid temperature (22 B010, provisional scale)", ENGINE, 0x22, 0xB010,
          0, 2, _F / 64, -32 * _F, "°C", -40, 160, every=SLOWLY),
    Extra("trans_temp", "Transmission fluid temperature", TRANSMISSION, 0x21, 0x30, 11, 1, 1, -50, "°C", -40, 160, every=SLOWLY),
    Extra("trans_temp_5c", "Transmission fluid temperature (variant 21 5C)", TRANSMISSION, 0x21, 0x5C, 4, 1, 1, -50, "°C", -40, 160, every=SLOWLY),
    Extra("trans_temp_04fe", "Transmission fluid temperature (variant 22 04FE)", TRANSMISSION, 0x22, 0x04FE, 0, 1, 1, -40, "°C", -40, 160, every=SLOWLY),
    Extra("oil_temp", "Engine oil temperature", ENGINE, 0x21, 0x2D, 7, 1, 1.8 * _F, (-83 - 32) * _F, "°C", -40, 160, every=SLOWLY),
    # 22 0121, raw - 64 °C (Wrangler Forum, a 3.6L owner). On two drives here it began level with the
    # coolant (12/29: 39 °F with coolant 41 °F) and then trailed it, as oil does; not checked against a
    # thermometer. The owner saw it stop at 203 °F.
    Extra("oil_temp_0121", "Engine oil temperature (22 0121)", ENGINE, 0x22, 0x0121, 0, 1, 1, -64, "°C", -40, 160, every=SLOWLY),
    Extra("oil_pressure", "Engine oil pressure", ENGINE, 0x22, 0x022A, 0, 1, 0.58 * 6.894757, 0, "kPa", 0, 900),
    Extra("knock_sensor_1", "Knock sensor 1", ENGINE, 0x22, 0x01A9, 0, 2, 1 / 13107, 0, "V", 0, 5),
    Extra("knock_sensor_2", "Knock sensor 2", ENGINE, 0x22, 0x01AA, 0, 2, 1 / 13107, 0, "V", 0, 5),
    Extra("knock_retard", "Short term knock retard", ENGINE, 0x22, 0x01AE, 0, 2, 0.5, 0, "°", 0, 30),
    Extra("ac_pressure", "A/C high side pressure", ENGINE, 0x22, 0x0329, 0, 1, 14, 0, "kPa", 0, 3570),
    # Injector pulse width (22 0234-0237 in OBDb, cylinders 1-4; 0238/0239 look like 5 and 6,
    # inferred). The set says 4 bytes and /1000 ms; the truck sends 2 bytes (12/15: 0245 023F
    # 023F 023E) and /1000 would be 0.58 ms at fast idle, too short to be real. The true scale is
    # unknown, so the raw count is logged.
    Extra("injector_raw_cyl1", "Injector pulse width, cylinder 1 (raw count, scale unknown)", ENGINE, 0x22, 0x0234,
          0, 2, 1, 0, "count", 0, 65535),
    Extra("injector_raw_cyl2", "Injector pulse width, cylinder 2 (raw count, scale unknown)", ENGINE, 0x22, 0x0235,
          0, 2, 1, 0, "count", 0, 65535),
    Extra("injector_raw_cyl3", "Injector pulse width, cylinder 3 (raw count, scale unknown)", ENGINE, 0x22, 0x0236,
          0, 2, 1, 0, "count", 0, 65535),
    Extra("injector_raw_cyl4", "Injector pulse width, cylinder 4 (raw count, scale unknown)", ENGINE, 0x22, 0x0237,
          0, 2, 1, 0, "count", 0, 65535),
    Extra("injector_raw_cyl5", "Injector pulse width, cylinder 5 (raw count; cylinder inferred)", ENGINE, 0x22, 0x0238,
          0, 2, 1, 0, "count", 0, 65535),
    Extra("injector_raw_cyl6", "Injector pulse width, cylinder 6 (raw count; cylinder inferred)", ENGINE, 0x22, 0x0239,
          0, 2, 1, 0, "count", 0, 65535),
    # Fuel mass per injection, cylinders 1-6 (22 0255-025A; OBDb names 1-4, 5-6 inferred). raw / 64;
    # the unit is inferred as mg per injection (OBDb gives none): 12/15 at 36 s read 03F4-0401 =
    # 15.8-16.0 where economy.py's estimate gave 17.1. Cylinder 1 is read on every pass: fuel used
    # and mpg are added up from it (economy.py); the others at the normal rate.
    Extra("fuel_mass_cyl1", "Fuel mass per injection, cylinder 1 (unit inferred)", ENGINE, 0x22, 0x0255,
          0, 2, 1 / 64, 0, "mg", 0, 400, every=1),
    Extra("fuel_mass_cyl2", "Fuel mass per injection, cylinder 2 (unit inferred)", ENGINE, 0x22, 0x0256,
          0, 2, 1 / 64, 0, "mg", 0, 400),
    Extra("fuel_mass_cyl3", "Fuel mass per injection, cylinder 3 (unit inferred)", ENGINE, 0x22, 0x0257,
          0, 2, 1 / 64, 0, "mg", 0, 400),
    Extra("fuel_mass_cyl4", "Fuel mass per injection, cylinder 4 (unit inferred)", ENGINE, 0x22, 0x0258,
          0, 2, 1 / 64, 0, "mg", 0, 400),
    Extra("fuel_mass_cyl5", "Fuel mass per injection, cylinder 5 (unit and cylinder inferred)", ENGINE, 0x22, 0x0259,
          0, 2, 1 / 64, 0, "mg", 0, 400),
    Extra("fuel_mass_cyl6", "Fuel mass per injection, cylinder 6 (unit and cylinder inferred)", ENGINE, 0x22, 0x025A,
          0, 2, 1 / 64, 0, "mg", 0, 400),
    # Required fuel charge, cylinders 1-6 (22 02B2-02B7), raw / 64, same unit: 0378-037B = 13.9 on 12/15.
    Extra("fuel_req_cyl1", "Required fuel charge, cylinder 1 (unit inferred)", ENGINE, 0x22, 0x02B2,
          0, 2, 1 / 64, 0, "mg", 0, 400),
    Extra("fuel_req_cyl2", "Required fuel charge, cylinder 2 (unit inferred)", ENGINE, 0x22, 0x02B3,
          0, 2, 1 / 64, 0, "mg", 0, 400),
    Extra("fuel_req_cyl3", "Required fuel charge, cylinder 3 (unit inferred)", ENGINE, 0x22, 0x02B4,
          0, 2, 1 / 64, 0, "mg", 0, 400),
    Extra("fuel_req_cyl4", "Required fuel charge, cylinder 4 (unit inferred)", ENGINE, 0x22, 0x02B5,
          0, 2, 1 / 64, 0, "mg", 0, 400),
    Extra("fuel_req_cyl5", "Required fuel charge, cylinder 5 (unit and cylinder inferred)", ENGINE, 0x22, 0x02B6,
          0, 2, 1 / 64, 0, "mg", 0, 400),
    Extra("fuel_req_cyl6", "Required fuel charge, cylinder 6 (unit and cylinder inferred)", ENGINE, 0x22, 0x02B7,
          0, 2, 1 / 64, 0, "mg", 0, 400),
    # Odometer (22 043B): raw x 8.192 miles, stored in km like every distance. 12/15: 33C5 = 108,569 mi
    # (not yet checked against the dash).
    Extra("odometer", "Odometer", ENGINE, 0x22, 0x043B, 0, 2, 8.192 * 1.609344, 0, "km", 0, 900_000, every=RARELY),
    # Torque converter slip (22 B028), signed rpm. One sample 01C1 = 449 where the gearing gave about
    # 453 with the converter unlocked in overdrive. Answers after the wake-up, like B010.
    Extra("tc_slip", "Torque converter slip", ENGINE, 0x22, 0xB028, 0, 2, 1, 0, "rpm", -3000, 3000, signed=True),
    # Finer manifold and barometric pressure, raw / 5 kPa: 00BE = 38.0 where PID 0B read 37; 01E9 = 97.8
    # where PID 33 read 97.
    Extra("map_fine", "Manifold pressure, fine", ENGINE, 0x22, 0x0174, 0, 2, 0.2, 0, "kPa", 0, 255),
    Extra("baro_fine", "Barometric pressure, fine", ENGINE, 0x22, 0x0109, 0, 2, 0.2, 0, "kPa", 50, 110, every=RARELY),
]

#: 2019 Chevrolet Trax 1.4T with the 6-speed automatic. GM puts the transmission computer at
#: 7E2 (replies 7EA). From the GM community PID lists and the OBDb Chevrolet-Trax set (answered
#: by another 2019 Trax in OBDb's test data); none tried on Bryan's car yet. Confirm temperatures
#: with a cold start (they should begin near outside air temperature).
_TRAX_TRANS, _TRAX_TIRES, _TRAX_TIRE_REPLY = 0x7E2, 0x241, 0x641
_PSI = 6.894757  # kPa per psi
TRAX = [
    Extra("trans_temp", "Transmission fluid temperature (22 1940)", _TRAX_TRANS, 0x22, 0x1940,
          0, 1, 1, -40, "°C", -40, 160, every=SLOWLY),
    Extra("gear", "Current gear", _TRAX_TRANS, 0x22, 0x199A, 0, 1, 1, 0, "gear", 0, 10),
    # Raw / 8, not the listed / 4: on the 12/28 idle engine speed less raw / 8 is the converter slip
    # (22 1991) in all 335 readings, 0.2 rpm apart on average; / 4 is 688 rpm off. Not signed: as a
    # signed number raw / 8 would turn negative above 4,096 rpm (inferred, not seen above 955 rpm).
    Extra("input_speed", "Transmission input shaft speed", _TRAX_TRANS, 0x22, 0x1941,
          0, 2, 0.125, 0, "rpm", 0, 8000),
    Extra("tc_slip", "Torque converter clutch slip", _TRAX_TRANS, 0x22, 0x1991,
          0, 2, 0.125, 0, "rpm", -3000, 3000, signed=True),
    Extra("boost", "Boost pressure, actual", ENGINE, 0x22, 0x20E3, 0, 2, 0.01, 0, "kPa", 0, 400),
    Extra("knock_retard_total", "Total knock retard", ENGINE, 0x22, 0x12D9, 0, 1, 0.45, 0, "°", 0, 115),
    Extra("misfire_hist_cyl1", "Misfire history, cylinder 1", ENGINE, 0x22, 0x1201, 0, 2, 1, 0, "count", 0, 65535),
    Extra("misfire_hist_cyl2", "Misfire history, cylinder 2", ENGINE, 0x22, 0x1202, 0, 2, 1, 0, "count", 0, 65535),
    Extra("misfire_hist_cyl3", "Misfire history, cylinder 3", ENGINE, 0x22, 0x1203, 0, 2, 1, 0, "count", 0, 65535),
    # Listed for cylinder 4, but not in the 2019 test data.
    Extra("misfire_hist_cyl4", "Misfire history, cylinder 4", ENGINE, 0x22, 0x1204, 0, 2, 1, 0, "count", 0, 65535),
    # Current misfires: cylinders 1 and 2 really are swapped in the list (1206 is cylinder 1).
    Extra("misfire_now_cyl1", "Misfires now, cylinder 1", ENGINE, 0x22, 0x1206, 0, 1, 1, 0, "count", 0, 255),
    Extra("misfire_now_cyl2", "Misfires now, cylinder 2", ENGINE, 0x22, 0x1205, 0, 1, 1, 0, "count", 0, 255),
    Extra("misfire_now_cyl3", "Misfires now, cylinder 3", ENGINE, 0x22, 0x1207, 0, 1, 1, 0, "count", 0, 255),
    Extra("misfire_now_cyl4", "Misfires now, cylinder 4", ENGINE, 0x22, 0x1208, 0, 1, 1, 0, "count", 0, 255),
    Extra("oil_temp", "Engine oil temperature, calculated", ENGINE, 0x22, 0x1154, 0, 1, 1, -40, "°C", -40, 160, every=SLOWLY),
    Extra("ac_pressure", "A/C high side pressure", ENGINE, 0x22, 0x1564, 0, 1, 2.02 * _PSI, 0, "kPa", 0, 3570),
    # x 0.6 - 21.6 psi; OBDb's test data has only engine-off values.
    Extra("oil_pressure", "Engine oil pressure", ENGINE, 0x22, 0x115C, 0, 1, 0.6 * _PSI, -21.6 * _PSI, "kPa", -20, 900),
    # Tire pressures from the tire module: asked at 241, it answers on 641 (not request + 8).
    Extra("tire_fl", "Tire pressure, front left", _TRAX_TIRES, 0x22, 0x5005, 0, 2, 1 / 16, 0, "kPa", 0, 500,
          every=RARELY, reply=_TRAX_TIRE_REPLY),
    Extra("tire_fr", "Tire pressure, front right", _TRAX_TIRES, 0x22, 0x5006, 0, 2, 1 / 16, 0, "kPa", 0, 500,
          every=RARELY, reply=_TRAX_TIRE_REPLY),
    Extra("tire_rr", "Tire pressure, rear right", _TRAX_TIRES, 0x22, 0x5007, 0, 2, 1 / 16, 0, "kPa", 0, 500,
          every=RARELY, reply=_TRAX_TIRE_REPLY),
    Extra("tire_rl", "Tire pressure, rear left", _TRAX_TIRES, 0x22, 0x5008, 0, 2, 1 / 16, 0, "kPa", 0, 500,
          every=RARELY, reply=_TRAX_TIRE_REPLY),
]

_BY_VEHICLE = {"jeep": EXTRAS, "trax": TRAX}


def active() -> list[Extra]:
    """The candidate readings for the vehicle profile in use."""
    return _BY_VEHICLE.get(vehicles.current().key, [])


def modules(entries: Sequence[Extra]) -> list[tuple[int, int | None]]:
    """The (module, reply address) pairs these entries are asked of, in a fixed order."""
    return sorted({(e.module, e.reply) for e in entries}, key=lambda m: (m[0], m[1] or 0))


def due(entries: Sequence[Extra], count: int) -> list[Extra]:
    """The entries to read on pass ``count`` of a drive, spread out so that only the first pass gets them all."""
    return [e for i, e in enumerate(entries) if count == 0 or (count + i) % max(1, e.every) == 0]


def wake(elm: Elm327) -> None:
    """Tester present, reply wanted (3E 01). The 2010 engine computer refuses many of its
    own items until it has had one; it refuses the usual 3E 00 outright."""
    try:
        elm.command("3E01")
    except ElmError:
        pass


def _probe_module(elm: Elm327, module: int, reply: int | None, wanted: list[Extra], failed: Counter,
                  later: list[str]) -> list[dict]:
    """``failed`` counts each item's errors over the tries: one that failed twice is passed over,
    so it doesn't cost the module's other readings."""
    found = []
    with elm.ecu(module, reply):
        wake(elm)
        for e in wanted:
            if failed[e.key] >= 2:
                continue
            try:
                data = elm.read_data(e.service, e.ident)
            except (ElmError, TransportError):
                failed[e.key] += 1
                raise
            value = e.decode(data) if data is not None else None
            if data is not None and value is None and e.key not in later:
                later.append(e.key)
            if value is not None:
                found.append({
                    "key": e.key, "name": e.name, "value": round(value, 2), "unit": e.unit,
                    "request": f"{module:03X} {e.service:02X}{e.ident:0{2 if e.service == 0x21 else 4}X}",
                    "raw": bytes(data).hex().upper(), "confirmed": e.confirmed,
                })
    return found


def probe(elm: Elm327, ask=None, later: list[str] | None = None) -> list[dict]:
    """Ask for every candidate once. Returns the ones the truck answered sensibly.

    ``ask`` makes each module's reads (default: just call it), see ``report.read_vehicle``.
    ``later``: gets the keys of those that answered something impossible. At key on the Jeep's
    transmission temperature can start at FF40 (1,023 °F) and be right seconds later."""
    found = []
    later = [] if later is None else later
    candidates = active()
    for module, reply in modules(candidates):
        wanted = [e for e in candidates if (e.module, e.reply) == (module, reply)]

        def read(module=module, reply=reply, wanted=wanted, failed=Counter()):
            return _probe_module(elm, module, reply, wanted, failed, later)

        try:
            found += read() if ask is None else ask(read)
        except ElmError:
            continue  # this module does not take direct requests; the standard data is unaffected
    return found
