"""What differs from car to car, as data: one JSON file per car in this folder.

``jeep.json`` and ``trax.json`` hold a car's names and folders, its modules and their
addresses, the wake-up request, and its manufacturer readings with their formulas. A new
reading, or a correction to a formula, is an edit to that file and nothing else.

A reading says where it comes from (``module``, ``service``, ``item``, as hex text), which
bytes of the answer it is (``byte``, ``bytes``, ``signed``) and how they become a value:
``raw * scale + offset`` in ``unit``. Values outside ``low``..``high`` are "not this reading".
``confirmed_by`` says what the reading was checked against on the car (a cold soak, a gauge,
a scan tool), or null while it is only a candidate. ``note`` is what is known about it.

The standard OBD-II readings are the same on every car and are not here (``pids.py``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from typing import Sequence


@dataclass(frozen=True)
class Reading:
    key: str
    name: str
    module: int            #: request address
    service: int
    item: int
    byte: int              #: index of the first data byte
    nbytes: int
    scale: float
    offset: float
    unit: str
    low: float
    high: float
    signed: bool = False
    every: int = 20        #: how often it is asked for, in passes of the present logger
    reply: int | None = None   #: where the module answers from, when not request + 8
    confirmed_by: str | None = None
    note: str = ""

    @property
    def column(self) -> str:
        """Its name in log.csv and the reports."""
        return f"x_{self.key}"

    @property
    def request(self) -> str:
        """What is sent for it, e.g. ``22B010``."""
        return f"{self.service:02X}{self.item:0{2 if self.service == 0x21 else 4}X}"

    def decode(self, data: Sequence[int]) -> float | None:
        """The value in ``data`` (the answer's bytes after the service and item), or None when
        the answer is too short or the value is outside what this reading can be."""
        if len(data) < self.byte + self.nbytes:
            return None
        raw = int.from_bytes(bytes(data[self.byte : self.byte + self.nbytes]), "big", signed=self.signed)
        value = raw * self.scale + self.offset
        return value if self.low <= value <= self.high else None


@dataclass(frozen=True)
class Module:
    key: str
    name: str
    request: int
    reply: int
    flow_control: dict | None = None
    note: str = ""


@dataclass(frozen=True)
class Car:
    key: str
    name: str
    description: str
    verified: bool
    app_title: str
    data_folder: str
    drive_label: str
    pi_host: str
    tire_in: float
    can_protocol: str
    broadcast: int
    engine: int
    transmission: int
    wake: str               #: the request that makes a module answer its own items, e.g. "3E01"
    wake_every_s: float
    modules: tuple[Module, ...] = ()
    scan_tool_modules: dict[int, str] = field(default_factory=dict)
    readings: tuple[Reading, ...] = ()
    recorder: bool = False  #: the in-car program records this car with ``recorder.py`` (tried on it)

    def readings_for(self, module: int, service: int, item: int) -> list[Reading]:
        """The readings carried by one answer (several can share an item)."""
        return [r for r in self.readings if (r.module, r.service, r.item) == (module, service, item)]

    def reply_address(self, module: int) -> int:
        for r in self.readings:
            if r.module == module and r.reply is not None:
                return r.reply
        for m in self.modules:
            if m.request == module:
                return m.reply
        return module + 8


def _hex(text: str) -> int:
    return int(text, 16)


#: The Pi's self-update carries single .py files only, so the copy of this module that is sent to
#: the Pi has the car files written into it here (``pisetup.package_files``). Empty on the PC.
_EMBEDDED: dict[str, dict] = {}


def keys() -> list[str]:
    """Every car there is a file for."""
    if _EMBEDDED:
        return sorted(_EMBEDDED)
    return sorted(p.name[:-5] for p in resources.files(__name__).iterdir() if p.name.endswith(".json"))


def for_the_pi() -> bytes:
    """This module as one file with every car's data in it."""
    docs = {k: json.loads(resources.files(__name__).joinpath(f"{k}.json").read_text(encoding="utf-8")) for k in keys()}
    source = resources.files(__name__).joinpath("__init__.py").read_text(encoding="utf-8").replace("\r\n", "\n")
    return (source + f"\n\n_EMBEDDED.update(json.loads({json.dumps(docs)!r}))\n").encode("utf-8")


@lru_cache(maxsize=None)
def load(key: str) -> Car:
    """The car with this key ("jeep", "trax"). ``KeyError`` when there is no such file."""
    key = (key or "").strip().lower()
    if key not in keys():
        raise KeyError(f"unknown car {key!r}; there is a file for: {', '.join(keys())}")
    doc = _EMBEDDED[key] if _EMBEDDED else json.loads(
        resources.files(__name__).joinpath(f"{key}.json").read_text(encoding="utf-8"))
    bus = doc["bus"]
    readings = tuple(
        Reading(key=r["key"], name=r["name"], module=_hex(r["module"]), service=_hex(r["service"]),
                item=_hex(r["item"]), byte=r["byte"], nbytes=r["bytes"], scale=r["scale"], offset=r["offset"],
                unit=r["unit"], low=r["low"], high=r["high"], signed=bool(r.get("signed")),
                every=int(r.get("every", 20)), reply=_hex(r["reply"]) if r.get("reply") else None,
                confirmed_by=r.get("confirmed_by"), note=r.get("note", ""))
        for r in doc["readings"])
    modules = tuple(
        Module(key=m["key"], name=m["name"], request=_hex(m["request"]), reply=_hex(m["reply"]),
               flow_control=m.get("flow_control"), note=m.get("note", ""))
        for m in doc.get("modules", []))
    return Car(
        key=doc["key"], name=doc["name"], description=doc["description"], verified=bool(doc["verified"]),
        app_title=doc["app_title"], data_folder=doc["data_folder"], drive_label=doc["drive_label"],
        pi_host=doc["pi_host"], tire_in=float(doc["tire_in"]), can_protocol=str(bus["can_protocol"]),
        broadcast=_hex(bus["broadcast"]), engine=_hex(bus["engine"]), transmission=_hex(bus["transmission"]),
        wake=bus["wake"], wake_every_s=float(bus["wake_every_s"]), modules=modules,
        scan_tool_modules={_hex(a): n for a, n in doc.get("scan_tool_modules", {}).items()}, readings=readings,
        recorder=bool(doc.get("recorder")))
